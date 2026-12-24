using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Loader;
using MegaCrit.Sts2.Core.Modding;
using SpireHost.Patches;

namespace SpireHost.Boot;

/// <summary>
/// Headless mod loader for BaseLib + Downfall + Hermit.
/// Loads compiled mod assemblies from <c>&lt;game-dir&gt;/mods/</c>, registers them with
/// <see cref="ModManager"/>, and runs their <c>[ModInitializer]</c> methods before
/// <c>ModelDb.Init()</c>, matching the real game's mod startup order without Godot FileAccess/PCK IO.
/// </summary>
public static class ModBootstrap
{
    public static readonly List<Assembly> LoadedModAssemblies = new List<Assembly>();

    public static bool TryInstall()
    {
        string modsDir = Path.Combine(GameAssemblies.GameDir, "mods");
        if (!Directory.Exists(modsDir))
        {
            return false;
        }
        string baseLibPath = Path.Combine(modsDir, "BaseLib.dll");
        string downfallPath = Path.Combine(modsDir, "Downfall.dll");
        string hermitPath = Path.Combine(modsDir, "Hermit.dll");
        if (!File.Exists(baseLibPath) || !File.Exists(downfallPath) || !File.Exists(hermitPath))
        {
            return false;
        }

        AssemblyLoadContext ctx = AssemblyLoadContext.Default;
        Assembly baseLibAsm = ctx.LoadFromAssemblyPath(baseLibPath);
        Assembly downfallAsm = ctx.LoadFromAssemblyPath(downfallPath);
        Assembly hermitAsm = ctx.LoadFromAssemblyPath(hermitPath);

        LoadedModAssemblies.Clear();
        LoadedModAssemblies.Add(baseLibAsm);
        LoadedModAssemblies.Add(downfallAsm);
        LoadedModAssemblies.Add(hermitAsm);

        // Register Mod entries in ModManager._mods so ReflectionHelper.ModTypes and ModManager.GetLoadedMods()
        // discover BaseLib, Downfall, and Hermit models cleanly.
        Mod baseLibMod = CreateMod("BaseLib", "BaseLib", "3.4.9", baseLibPath, new List<Assembly> { baseLibAsm });
        Mod downfallMod = CreateMod("Downfall", "Downfall", "0.1.29", downfallPath, new List<Assembly> { downfallAsm, hermitAsm });

        FieldInfo modsField = typeof(ModManager).GetField("_mods", BindingFlags.Static | BindingFlags.NonPublic)
            ?? throw new MissingFieldException("ModManager._mods");
        List<Mod> modsList = (List<Mod>)(modsField.GetValue(null) ?? new List<Mod>());
        modsList.Clear();
        modsList.Add(baseLibMod);
        modsList.Add(downfallMod);
        modsField.SetValue(null, modsList);

        PropertyInfo stateProp = typeof(ModManager).GetProperty("State", BindingFlags.Static | BindingFlags.Public)
            ?? throw new MissingMemberException("ModManager.State");
        MethodInfo stateSetter = stateProp.GetSetMethod(nonPublic: true) ?? throw new MissingMethodException("ModManager.State setter");
        object initializedState = Enum.Parse(stateProp.PropertyType, "Initialized");
        stateSetter.Invoke(null, new[] { initializedState });

        FieldInfo initCalled = typeof(ModManager).GetField("_initializeCalled", BindingFlags.Static | BindingFlags.NonPublic);
        initCalled?.SetValue(null, true);

        // Associate assemblies with their mod IDs.
        ModManager.AssociateAssemblyWithMod("BaseLib", baseLibAsm);
        ModManager.AssociateAssemblyWithMod("Downfall", downfallAsm);
        ModManager.AssociateAssemblyWithMod("Downfall", hermitAsm);

        // Stub Godot engine-only APIs touched by BaseLib/Downfall during initialization.
        InstallModGodotStubs(baseLibAsm, downfallAsm);

        // Run initializers in dependency order: BaseLib -> Downfall (which initializes Hermit).
        InvokeInitializer(baseLibAsm, "BaseLib.BaseLibMain", "Initialize");
        InvokeOnModDetected(baseLibMod);
        InvokeInitializer(downfallAsm, "Downfall.DownfallCode.DownfallMainFile", "Initialize");
        InvokeOnModDetected(downfallMod);

        PatchRegistry.Note("headless-mod-loader", "MegaCrit.Sts2.Core.Modding.ModManager", "headless mod init", PatchCategory.Plumbing,
            "Loaded BaseLib.dll, Downfall.dll, and Hermit.dll from host/game/mods/ and ran their [ModInitializer] hooks before ModelDb.Init().");
        return true;
    }

    private static Mod CreateMod(string id, string name, string version, string path, List<Assembly> assemblies)
    {
        ModManifest manifest = new ModManifest
        {
            id = id,
            name = name,
            version = version,
            hasDll = true,
            hasPck = false,
            affectsGameplay = true,
        };
        return new Mod
        {
            modSource = ModSource.ModsDirectory,
            path = path,
            state = ModLoadState.Loaded,
            manifest = manifest,
            assemblies = assemblies,
            errors = new List<MegaCrit.Sts2.Core.Localization.LocString>(),
        };
    }

    private static void InvokeInitializer(Assembly asm, string typeName, string methodName)
    {
        Type? t = asm.GetType(typeName);
        if (t == null)
        {
            throw new TypeLoadException($"Mod initializer type {typeName} not found in {asm.GetName().Name}");
        }
        MethodInfo? m = t.GetMethod(methodName, BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (m == null)
        {
            throw new MissingMethodException(typeName, methodName);
        }
        HostLog.Info($"mod-init: calling {typeName}.{methodName}()");
        m.Invoke(null, null);
    }

    private static void InvokeOnModDetected(Mod mod)
    {
        MethodInfo? m = typeof(ModManager).GetMethod("InvokeOnModDetected", BindingFlags.Static | BindingFlags.NonPublic);
        m?.Invoke(null, new object[] { mod });
    }

    private static void InstallModGodotStubs(Assembly baseLibAsm, Assembly downfallAsm)
    {
        var skip = PatchRegistry.M(typeof(ModBootstrap), nameof(SkipVoid));

        // Skip BaseLib's Godot.Logger creation inside BaseLibMain.Initialize() via transpiler.
        MethodInfo? baseLibInit = baseLibAsm.GetType("BaseLib.BaseLibMain")
            ?.GetMethod("Initialize", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (baseLibInit != null)
        {
            PatchRegistry.Transpiler("mod-baselib-skip-godot-logger", baseLibInit,
                PatchRegistry.M(typeof(ModBootstrap), nameof(StripLogListenerTranspiler)),
                PatchCategory.Plumbing,
                "Removes new LogListener() + Godot.OS.AddLogger() from BaseLibMain.Initialize() so Godot.Logger..cctor does not fail headlessly.");
        }

        var lookupScripts = HarmonyLib.AccessTools.Method(typeof(Godot.Bridge.ScriptManagerBridge), "LookupScriptsInAssembly");
        if (lookupScripts != null)
        {
            PatchRegistry.Prefix("mod-godot-lookup-scripts", lookupScripts, skip, PatchCategory.Plumbing,
                "Skip Godot ScriptManagerBridge.LookupScriptsInAssembly headlessly (no Godot scene scripts).");
        }

        var getUserDataDir = HarmonyLib.AccessTools.Method(typeof(Godot.OS), nameof(Godot.OS.GetUserDataDir));
        if (getUserDataDir != null)
        {
            PatchRegistry.Prefix("mod-godot-os-get-user-data-dir", getUserDataDir,
                PatchRegistry.M(typeof(ModBootstrap), nameof(UserDataDirPrefix)),
                PatchCategory.Plumbing,
                "BaseLib ModConfig reads Godot.OS.GetUserDataDir(); return an isolated temp directory headlessly.");
        }

        MethodInfo? initPool = downfallAsm.GetType("Downfall.DownfallCode.Nodes.NCustomCardHolder")
            ?.GetMethod("InitPool", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (initPool != null)
        {
            PatchRegistry.Prefix("mod-downfall-skip-card-holder-pool", initPool, skip, PatchCategory.Plumbing,
                "NCustomCardHolder.InitPool prewarms Godot UI scene nodes; skip headlessly.");
        }

        MethodInfo? registerBank = downfallAsm.GetType("Downfall.DownfallCode.Audio.FmodStudio")
            ?.GetMethod("RegisterBank", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (registerBank != null)
        {
            PatchRegistry.Prefix("mod-downfall-skip-fmod-bank", registerBank, skip, PatchCategory.Plumbing,
                "FmodStudio.RegisterBank loads audio banks; skip headlessly.");
        }

        MethodInfo? workshopPlaytime = downfallAsm.GetType("Downfall.DownfallCode.Utils.WorkshopPlaytime")
            ?.GetMethod("Register", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (workshopPlaytime != null)
        {
            PatchRegistry.Prefix("mod-downfall-skip-workshop-playtime", workshopPlaytime, skip, PatchCategory.Plumbing,
                "WorkshopPlaytime.Register hooks Steam playtime tracking; skip headlessly.");
        }
    }

    private static bool UserDataDirPrefix(ref string __result)
    {
        string dir = Path.Combine(Path.GetTempPath(), "spirehost_userdata");
        Directory.CreateDirectory(dir);
        __result = dir;
        return false;
    }

    private static IEnumerable<HarmonyLib.CodeInstruction> StripLogListenerTranspiler(IEnumerable<HarmonyLib.CodeInstruction> instructions)
    {
        foreach (var ins in instructions)
        {
            if (ins.operand is MethodBase mb &&
                ((mb.DeclaringType?.FullName == "BaseLib.Patches.Utils.LogListener") ||
                 (mb.DeclaringType == typeof(Godot.OS) && mb.Name == "AddLogger")))
            {
                yield return new HarmonyLib.CodeInstruction(System.Reflection.Emit.OpCodes.Nop);
                continue;
            }
            yield return ins;
        }
    }

    private static bool SkipVoid() => false;
}
