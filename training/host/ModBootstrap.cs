using System;
using System.Collections.Generic;
using System.IO;
using System.Linq;
using System.Reflection;
using System.Runtime.Loader;
using System.Text.Json;
using System.Threading.Tasks;
using MegaCrit.Sts2.Core.CardSelection;
using MegaCrit.Sts2.Core.Commands;
using MegaCrit.Sts2.Core.Entities.Cards;
using MegaCrit.Sts2.Core.Entities.Players;
using MegaCrit.Sts2.Core.GameActions.Multiplayer;
using MegaCrit.Sts2.Core.Models;
using MegaCrit.Sts2.Core.Modding;
using SpireHost.Patches;

namespace SpireHost.Boot;

/// <summary>
/// Headless mod loader for BaseLib + Downfall (all 8 characters).
/// Loads compiled mod assemblies from <c>&lt;game-dir&gt;/mods/</c>, registers them with
/// <see cref="ModManager"/>, and runs their <c>[ModInitializer]</c> methods before
/// <c>ModelDb.Init()</c>, matching the real game's mod startup order without Godot FileAccess/PCK IO.
/// </summary>
public static class ModBootstrap
{
    public static readonly List<Assembly> LoadedModAssemblies = new List<Assembly>();

    private static MethodInfo? _awakenedMarkAwakened;
    private static MethodInfo? _awakenedOnAwaken;

    private static readonly string[] DefaultDownfallExtraDlls =
    {
        "Automaton.dll",
        "Awakened.dll",
        "Champ.dll",
        "SlimeBoss.dll",
        "Hermit.dll",
        "Guardian.dll",
        "Snecko.dll",
        "Hexaghost.dll",
    };

    private static IReadOnlyList<string> ReadExtraDlls(string modsDir)
    {
        string manifestPath = Path.Combine(modsDir, "Downfall.json");
        if (!File.Exists(manifestPath))
        {
            return DefaultDownfallExtraDlls;
        }
        try
        {
            using JsonDocument doc = JsonDocument.Parse(File.ReadAllBytes(manifestPath));
            if (doc.RootElement.TryGetProperty("extra_dlls", out JsonElement arr) && arr.ValueKind == JsonValueKind.Array)
            {
                List<string> list = new List<string>();
                foreach (JsonElement item in arr.EnumerateArray())
                {
                    string? dll = item.GetString();
                    if (!string.IsNullOrWhiteSpace(dll))
                    {
                        list.Add(dll);
                    }
                }
                if (list.Count > 0)
                {
                    return list;
                }
            }
        }
        catch (Exception ex)
        {
            HostLog.Info($"mod-init: failed to parse Downfall.json ({ex.Message}); falling back to default extra_dlls list.");
        }
        return DefaultDownfallExtraDlls;
    }

    public static bool TryInstall()
    {
        string modsDir = Path.Combine(GameAssemblies.GameDir, "mods");
        if (!Directory.Exists(modsDir))
        {
            return false;
        }
        string baseLibPath = Path.Combine(modsDir, "BaseLib.dll");
        string downfallPath = Path.Combine(modsDir, "Downfall.dll");
        if (!File.Exists(baseLibPath) || !File.Exists(downfallPath))
        {
            return false;
        }

        IReadOnlyList<string> extraDllNames = ReadExtraDlls(modsDir);
        List<string> extraDllPaths = new List<string>();
        foreach (string dllName in extraDllNames)
        {
            string p = Path.Combine(modsDir, dllName);
            if (File.Exists(p))
            {
                extraDllPaths.Add(p);
            }
        }
        if (extraDllPaths.Count == 0)
        {
            return false;
        }

        AssemblyLoadContext ctx = AssemblyLoadContext.Default;
        Assembly baseLibAsm = ctx.LoadFromAssemblyPath(baseLibPath);
        Assembly downfallAsm = ctx.LoadFromAssemblyPath(downfallPath);
        List<Assembly> downfallAssemblies = new List<Assembly> { downfallAsm };

        LoadedModAssemblies.Clear();
        LoadedModAssemblies.Add(baseLibAsm);
        LoadedModAssemblies.Add(downfallAsm);

        foreach (string extraPath in extraDllPaths)
        {
            Assembly extraAsm = ctx.LoadFromAssemblyPath(extraPath);
            downfallAssemblies.Add(extraAsm);
            LoadedModAssemblies.Add(extraAsm);
        }

        // Register Mod entries in ModManager._mods so ReflectionHelper.ModTypes and ModManager.GetLoadedMods()
        // discover BaseLib, Downfall, and all Downfall character models cleanly.
        Mod baseLibMod = CreateMod("BaseLib", "BaseLib", "3.4.9", baseLibPath, new List<Assembly>());
        Mod downfallMod = CreateMod("Downfall", "Downfall", "0.1.29", downfallPath, new List<Assembly>());

        FieldInfo modsField = typeof(ModManager).GetField("_mods", BindingFlags.Static | BindingFlags.NonPublic)
            ?? throw new MissingFieldException("ModManager._mods");
        List<Mod> modsList = (List<Mod>?)modsField.GetValue(null) ?? new List<Mod>();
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

        // Associate assemblies with their mod IDs and ensure each assembly appears once in mod.assemblies.
        ModManager.AssociateAssemblyWithMod("BaseLib", baseLibAsm);
        if (!baseLibMod.assemblies.Contains(baseLibAsm))
        {
            baseLibMod.assemblies.Add(baseLibAsm);
        }
        foreach (Assembly asm in downfallAssemblies)
        {
            ModManager.AssociateAssemblyWithMod("Downfall", asm);
            if (!downfallMod.assemblies.Contains(asm))
            {
                downfallMod.assemblies.Add(asm);
            }
        }

        // Stub Godot engine-only APIs touched by BaseLib/Downfall during initialization.
        InstallModGodotStubs(baseLibAsm, downfallAsm, downfallAssemblies);

        // Run initializers in dependency order: BaseLib -> Downfall (which initializes all loaded character submods).
        InvokeInitializer(baseLibAsm, "BaseLib.BaseLibMain", "Initialize");
        InvokeOnModDetected(baseLibMod);
        InvokeInitializer(downfallAsm, "Downfall.DownfallCode.DownfallMainFile", "Initialize");
        InvokeOnModDetected(downfallMod);

        string loadedNames = string.Join(", ", downfallAssemblies.Select(a => a.GetName().Name + ".dll"));
        PatchRegistry.Note("headless-mod-loader", "MegaCrit.Sts2.Core.Modding.ModManager", "headless mod init", PatchCategory.Plumbing,
            $"Loaded BaseLib.dll and {loadedNames} from host/game/mods/ and ran their [ModInitializer] hooks before ModelDb.Init().");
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

    private static void InstallModGodotStubs(Assembly baseLibAsm, Assembly downfallAsm, IReadOnlyList<Assembly> downfallAssemblies)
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

        // Skip Downfall RichTextEffectRegistry (constructs Godot.RichTextEffect subclasses, which fail headlessly).
        MethodInfo? rteInstallInto = downfallAsm.GetType("Downfall.DownfallCode.Utils.RichTextEffectRegistry")
            ?.GetMethod("InstallInto", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (rteInstallInto != null)
        {
            PatchRegistry.Prefix("mod-downfall-skip-richtext-install", rteInstallInto, skip, PatchCategory.Plumbing,
                "RichTextEffectRegistry.InstallInto attaches Godot.RichTextEffect instances to labels; skip headlessly.");
        }

        MethodInfo? rtePatchPostfix = downfallAsm.GetType("Downfall.DownfallCode.Patches.RichTextEffectRegistryPatch")
            ?.GetMethod("Postfix", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (rtePatchPostfix != null)
        {
            PatchRegistry.Prefix("mod-downfall-skip-richtext-patch", rtePatchPostfix, skip, PatchCategory.Plumbing,
                "RichTextEffectRegistryPatch.Postfix installs Godot.RichTextEffect instances; skip headlessly.");
        }

        // Skip BaseLib's custom card portrait ResourceLoader lookup headlessly (prevents NRE in SneckoPoolSelection -> CharacterCard.Create).
        MethodInfo? useAltTexture = baseLibAsm.GetType("BaseLib.Abstracts.CustomCardPortraitPath")
            ?.GetMethod("UseAltTexture", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (useAltTexture != null)
        {
            PatchRegistry.Prefix("mod-baselib-skip-custom-portrait-path", useAltTexture,
                PatchRegistry.M(typeof(ModBootstrap), nameof(ReturnTruePrefix)),
                PatchCategory.Plumbing,
                "BaseLib CustomCardPortraitPath.UseAltTexture invokes Godot ResourceLoader; return true so CardModel.get_PortraitPath falls back cleanly headlessly.");
        }

        // Skip Guardian GemCannon Node2D VFX creator headlessly (caller checks NCombatRoom.Instance before AddChildSafely).
        Assembly? guardianAsm = downfallAssemblies.FirstOrDefault(a => a.GetName().Name == "Guardian");
        MethodInfo? gemShootCreate = guardianAsm?.GetType("Guardian.GuardianCode.Vfx.NGemShootEffect")
            ?.GetMethod("Create", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (gemShootCreate != null)
        {
            PatchRegistry.Prefix("mod-guardian-skip-gem-shoot-vfx", gemShootCreate, skip, PatchCategory.Plumbing,
                "NGemShootEffect.Create constructs a Godot.Node2D VFX; skip headlessly (return null).");
        }

        // Skip Hexaghost Ghostflame Node2D fireball VFX headlessly.
        Assembly? hexaghostAsm = downfallAssemblies.FirstOrDefault(a => a.GetName().Name == "Hexaghost");
        MethodInfo? ghostflameSpawnVfx = hexaghostAsm?.GetType("Hexaghost.HexaghostCode.Core.GhostflameModel")
            ?.GetMethod("SpawnVfx", BindingFlags.Instance | BindingFlags.Public | BindingFlags.NonPublic);
        if (ghostflameSpawnVfx != null)
        {
            PatchRegistry.Prefix("mod-hexaghost-skip-ghostflame-vfx", ghostflameSpawnVfx, skip, PatchCategory.Plumbing,
                "GhostflameModel.SpawnVfx instantiates NFireballEffect (Godot.Node2D); skip headlessly.");
        }

        MethodInfo? fireballCreate = hexaghostAsm?.GetType("Hexaghost.HexaghostCode.Vfx.NFireballEffect")
            ?.GetMethod("Create", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (fireballCreate != null)
        {
            PatchRegistry.Prefix("mod-hexaghost-skip-fireball-vfx", fireballCreate, skip, PatchCategory.Plumbing,
                "NFireballEffect.Create constructs a Godot.Node2D VFX; skip headlessly (return null).");
        }

        // Fix AwakenedCmd.Awaken headlessly: the original method returns early when NCombatRoom.Instance is null
        // (skipping AwakenedHook.OnAwaken, so in-hand/spellbook spells fail to upgrade and DemonGlyph never fires).
        Assembly? awakenedAsm = downfallAssemblies.FirstOrDefault(a => a.GetName().Name == "Awakened");
        MethodInfo? awakenedAwaken = awakenedAsm?.GetType("Awakened.AwakenedCode.Core.AwakenedCmd")
            ?.GetMethod("Awaken", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        _awakenedMarkAwakened = awakenedAsm?.GetType("Awakened.AwakenedCode.Core.AwakenedModel")
            ?.GetMethod("MarkAwakened", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        _awakenedOnAwaken = awakenedAsm?.GetType("Awakened.AwakenedCode.Events.AwakenedHook")
            ?.GetMethod("OnAwaken", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
        if (awakenedAwaken != null && _awakenedMarkAwakened != null && _awakenedOnAwaken != null)
        {
            PatchRegistry.Prefix("mod-awakened-headless-awaken", awakenedAwaken,
                PatchRegistry.M(typeof(ModBootstrap), nameof(AwakenedAwakenHeadlessPrefix)),
                PatchCategory.Plumbing,
                "Headless AwakenedCmd.Awaken: skip NCombatRoom VFX lookup and invoke AwakenedHook.OnAwaken directly.");
        }

        // Bridge DownfallCardSelectionCmd.MulitPileSelect (used by Awakened MiddenHeap and Automaton) to vanilla
        // CardSelectCmd.FromSimpleGrid headlessly so TestMode does not silently return an empty selection.
        Type? downfallSelCmd = downfallAsm.GetType("Downfall.DownfallCode.Commands.DownfallCardSelectionCmd");
        MethodInfo? multiPileSelect = downfallSelCmd
            ?.GetMethods(BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic)
            .FirstOrDefault(m =>
            {
                if (m.Name != "MulitPileSelect") return false;
                ParameterInfo[] ps = m.GetParameters();
                return ps.Length == 5
                    && ps[0].ParameterType == typeof(PlayerChoiceContext)
                    && ps[1].ParameterType == typeof(Player)
                    && ps[2].ParameterType == typeof(CardSelectorPrefs)
                    && ps[3].ParameterType == typeof(Func<CardModel, bool>)
                    && ps[4].ParameterType == typeof(PileType[]);
            });
        if (multiPileSelect != null)
        {
            PatchRegistry.Prefix("mod-downfall-headless-multipile-select", multiPileSelect,
                PatchRegistry.M(typeof(ModBootstrap), nameof(MulitPileSelectHeadlessPrefix)),
                PatchCategory.Plumbing,
                "Headless DownfallCardSelectionCmd.MulitPileSelect: route multi-pile candidates through CardSelectCmd.FromSimpleGrid.");
        }

        foreach (Assembly subAsm in downfallAssemblies)
        {
            string? subName = subAsm.GetName().Name;
            if (string.IsNullOrEmpty(subName) || subName == "Downfall")
            {
                continue;
            }
            MethodInfo? subInit = subAsm.GetType($"{subName}.{subName}Code.{subName}MainFile")
                ?.GetMethod("Initialize", BindingFlags.Static | BindingFlags.Public | BindingFlags.NonPublic);
            if (subInit != null)
            {
                PatchRegistry.Transpiler($"mod-downfall-skip-richtext-{subName.ToLowerInvariant()}", subInit,
                    PatchRegistry.M(typeof(ModBootstrap), nameof(StripRichTextEffectTranspiler)),
                    PatchCategory.Plumbing,
                    $"Removes RichTextEffectRegistry.Register<T>() calls from {subName}MainFile.Initialize() so Godot.RichTextEffect..cctor does not fail headlessly.");
            }
        }
    }

    private static IEnumerable<HarmonyLib.CodeInstruction> StripRichTextEffectTranspiler(IEnumerable<HarmonyLib.CodeInstruction> instructions)
    {
        foreach (var ins in instructions)
        {
            if (ins.operand is MethodBase mb &&
                mb.DeclaringType?.FullName == "Downfall.DownfallCode.Utils.RichTextEffectRegistry" &&
                mb.Name == "Register" &&
                mb.GetParameters().Length == 0)
            {
                yield return new HarmonyLib.CodeInstruction(System.Reflection.Emit.OpCodes.Nop);
                continue;
            }
            yield return ins;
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

    private static bool ReturnTruePrefix(ref bool __result)
    {
        __result = true;
        return false;
    }

    private static bool AwakenedAwakenHeadlessPrefix(Player player, PlayerChoiceContext ctx, ref Task __result)
    {
        __result = RunHeadlessAwakenAsync(player, ctx);
        return false;
    }

    private static async Task RunHeadlessAwakenAsync(Player player, PlayerChoiceContext ctx)
    {
        if (player == null || _awakenedMarkAwakened == null || _awakenedOnAwaken == null)
        {
            return;
        }
        bool marked = (bool)(_awakenedMarkAwakened.Invoke(null, new object[] { player }) ?? false);
        if (!marked)
        {
            return;
        }
        var cs = player.Creature?.CombatState;
        if (cs == null)
        {
            return;
        }
        Task? hookTask = _awakenedOnAwaken.Invoke(null, new object[] { cs, ctx, player }) as Task;
        if (hookTask != null)
        {
            await hookTask;
        }
    }

    private static bool MulitPileSelectHeadlessPrefix(
        object[] __args,
        ref Task<IEnumerable<CardModel>> __result)
    {
        if (__args == null || __args.Length < 5)
        {
            return true;
        }
        var ctx = __args[0] as PlayerChoiceContext;
        var player = __args[1] as Player;
        if (ctx == null || player == null || __args[2] is not CardSelectorPrefs prefs)
        {
            return true;
        }
        var filter = __args[3] as Func<CardModel, bool>;
        var piles = __args[4] as PileType[];
        if (piles == null || piles.Length == 0)
        {
            __result = Task.FromResult<IEnumerable<CardModel>>(Array.Empty<CardModel>());
            return false;
        }
        var candidates = new List<CardModel>();
        var seen = new HashSet<CardModel>(ReferenceEqualityComparer.Instance);
        foreach (PileType pileType in piles)
        {
            CardPile? pile = CardPile.Get(pileType, player);
            if (pile == null)
            {
                continue;
            }
            foreach (CardModel card in pile.Cards)
            {
                if ((filter == null || filter(card)) && seen.Add(card))
                {
                    candidates.Add(card);
                }
            }
        }
        if (candidates.Count == 0)
        {
            __result = Task.FromResult<IEnumerable<CardModel>>(Array.Empty<CardModel>());
            return false;
        }
        __result = CardSelectCmd.FromSimpleGrid(ctx, candidates, player, prefs);
        return false;
    }

    private static bool SkipVoid() => false;
}
