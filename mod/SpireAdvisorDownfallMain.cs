using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Text.Json;
using HarmonyLib;
using MegaCrit.Sts2.Core.Logging;
using MegaCrit.Sts2.Core.Modding;

namespace SpireAdvisorDownfall;

[ModInitializer(nameof(Initialize))]
public static class SpireAdvisorDownfallMain
{
    public const string ModId = "SpireAdvisorDownfall";
    private static readonly Logger Log = new(ModId, LogType.Generic);

    // Vanilla STS2 characters occupy IDs 0..10; append-only Downfall characters start at index 11.
    private const int FirstModCharacterId = 11;

    private static string _modDir = "";
    private static string _downfallVocabDir = "";
    private static string _pyHookDir = "";
    private static readonly List<(string Keyword, string CharacterId)> _modCharacters = new();

    public static void Initialize()
    {
        try
        {
            _modDir = Path.GetDirectoryName(Assembly.GetExecutingAssembly().Location) ?? "";
            _downfallVocabDir = Path.Combine(_modDir, "vocab");
            _pyHookDir = Path.Combine(_modDir, "py_hook");

            LoadModCharactersFromVocab();

            var harmony = new Harmony("community.spireadvisor.downfall");

            // 1. Hook SpireAdvisor.Advisor.FrameSource..ctor(string vocabDir, string gameVersion)
            try
            {
                Type? frameSourceType = AccessTools.TypeByName("SpireAdvisor.Advisor.FrameSource");
                ConstructorInfo? fsCtor = frameSourceType != null
                    ? AccessTools.Constructor(frameSourceType, new[] { typeof(string), typeof(string) })
                    : null;
                if (fsCtor != null)
                {
                    harmony.Patch(fsCtor, prefix: new HarmonyMethod(typeof(SpireAdvisorDownfallMain), nameof(FrameSourceCtorPrefix)));
                    Log.Info("Hooked SpireAdvisor.Advisor.FrameSource..ctor -> " + _downfallVocabDir);
                }
                else
                {
                    Log.Warn("SpireAdvisor.Advisor.FrameSource..ctor not found; Downfall vocab redirect skipped.");
                }
            }
            catch (Exception e)
            {
                Log.Warn("FrameSource..ctor hook failed: " + e.Message);
            }

            // 2a. Hook SpireAdvisor.Net.Win32ProcessLauncher.Launch(...) (Windows path ignores psi.Environment)
            try
            {
                Type? win32LauncherType = AccessTools.TypeByName("SpireAdvisor.Net.Win32ProcessLauncher");
                MethodInfo? win32Launch = win32LauncherType != null
                    ? AccessTools.Method(win32LauncherType, "Launch")
                    : null;
                if (win32Launch != null)
                {
                    harmony.Patch(win32Launch, prefix: new HarmonyMethod(typeof(SpireAdvisorDownfallMain), nameof(Win32LaunchPrefix)));
                    Log.Info("Hooked SpireAdvisor.Net.Win32ProcessLauncher.Launch -> PYTHONPATH+=" + _pyHookDir);
                }
            }
            catch (Exception e)
            {
                Log.Warn("Win32ProcessLauncher.Launch hook failed: " + e.Message);
            }

            // 2b. Hook SpireAdvisor.Net.ManagedServer.BuildStartInfo(...) (non-Windows fallback)
            try
            {
                Type? managedServerType = AccessTools.TypeByName("SpireAdvisor.Net.ManagedServer");
                MethodInfo? buildStartInfo = managedServerType != null
                    ? AccessTools.Method(managedServerType, "BuildStartInfo")
                    : null;
                if (buildStartInfo != null)
                {
                    harmony.Patch(buildStartInfo, postfix: new HarmonyMethod(typeof(SpireAdvisorDownfallMain), nameof(BuildStartInfoPostfix)));
                    Log.Info("Hooked SpireAdvisor.Net.ManagedServer.BuildStartInfo -> PYTHONPATH+=" + _pyHookDir);
                }
            }
            catch (Exception e)
            {
                Log.Warn("ManagedServer.BuildStartInfo hook failed: " + e.Message);
            }

            // 3. Optional UI polish: map Downfall checkpoint filenames to character IDs dynamically from vocab.json
            try
            {
                Type? advisorLoopType = AccessTools.TypeByName("SpireAdvisor.Advisor.AdvisorLoop");
                MethodInfo? guessChar = advisorLoopType != null
                    ? AccessTools.Method(advisorLoopType, "GuessCharFromFileName", new[] { typeof(string) })
                    : null;
                if (guessChar != null)
                {
                    harmony.Patch(guessChar, postfix: new HarmonyMethod(typeof(SpireAdvisorDownfallMain), nameof(GuessCharPostfix)));
                    Log.Info($"Hooked SpireAdvisor.Advisor.AdvisorLoop.GuessCharFromFileName ({_modCharacters.Count} Downfall character(s))");
                }
            }
            catch (Exception e)
            {
                Log.Warn("Optional GuessCharFromFileName hook skipped: " + e.Message);
            }

            // 4. Mod load order fix: SpireAdvisor initializes before SpireAdvisorDownfall and already
            //    calls Server.Start(). Request a clean restart so the managed Python server relaunches
            //    with our environment hook active.
            try
            {
                Type? entryType = AccessTools.TypeByName("SpireAdvisor.Entry");
                FieldInfo? serverField = entryType != null ? AccessTools.Field(entryType, "Server") : null;
                object? serverObj = serverField?.GetValue(null);
                if (serverObj != null)
                {
                    MethodInfo? reqRestart = AccessTools.Method(serverObj.GetType(), "RequestRestart");
                    if (reqRestart != null)
                    {
                        Log.Info("Requesting SpireAdvisor ManagedServer restart to activate Downfall Python hook...");
                        reqRestart.Invoke(serverObj, null);
                    }
                }
            }
            catch (Exception e)
            {
                Log.Warn("ManagedServer RequestRestart failed: " + e.Message);
            }
        }
        catch (Exception e)
        {
            Log.Error("SpireAdvisorDownfall Initialize failed: " + e);
        }
    }

    private static void LoadModCharactersFromVocab()
    {
        _modCharacters.Clear();
        string vocabPath = Path.Combine(_downfallVocabDir, "vocab.json");
        if (!File.Exists(vocabPath))
        {
            return;
        }
        try
        {
            using var doc = JsonDocument.Parse(File.ReadAllText(vocabPath));
            if (!doc.RootElement.TryGetProperty("categories", out JsonElement categories) ||
                categories.ValueKind != JsonValueKind.Object ||
                !categories.TryGetProperty("character", out JsonElement characterCat) ||
                characterCat.ValueKind != JsonValueKind.Object ||
                !characterCat.TryGetProperty("entries", out JsonElement chars) ||
                chars.ValueKind != JsonValueKind.Array)
            {
                Log.Warn("vocab.json missing categories.character.entries array.");
                return;
            }
            int idx = 0;
            foreach (JsonElement elem in chars.EnumerateArray())
            {
                if (idx >= FirstModCharacterId && elem.ValueKind == JsonValueKind.String)
                {
                    string charId = elem.GetString() ?? "";
                    if (!string.IsNullOrEmpty(charId) && !charId.StartsWith('<'))
                    {
                        // Extract short keyword (e.g. "HERMIT-HERMIT" -> "hermit", "AWAKENED-AWAKENED" -> "awakened")
                        string shortName = charId.Contains('-') ? charId.Split('-')[0] : charId;
                        if (!string.IsNullOrEmpty(shortName))
                        {
                            _modCharacters.Add((shortName.ToLowerInvariant(), charId));
                        }
                    }
                }
                idx++;
            }
        }
        catch (Exception e)
        {
            Log.Warn("Failed to parse Downfall characters from vocab.json: " + e.Message);
        }
    }

    private static void FrameSourceCtorPrefix(ref string vocabDir)
    {
        try
        {
            if (Directory.Exists(_downfallVocabDir) &&
                File.Exists(Path.Combine(_downfallVocabDir, "vocab.json")) &&
                File.Exists(Path.Combine(_downfallVocabDir, "catalog.json")))
            {
                Log.Info($"Redirecting SpireAdvisor FrameSource vocabDir: {vocabDir} -> {_downfallVocabDir}");
                vocabDir = _downfallVocabDir;
            }
        }
        catch (Exception e)
        {
            Log.Warn("FrameSourceCtorPrefix error: " + e.Message);
        }
    }

    private static void Win32LaunchPrefix(ref IDictionary<string, string?>? envOverrides)
    {
        try
        {
            var dict = envOverrides != null
                ? new Dictionary<string, string?>(envOverrides, StringComparer.OrdinalIgnoreCase)
                : new Dictionary<string, string?>(StringComparer.OrdinalIgnoreCase);

            if (Directory.Exists(_pyHookDir))
            {
                string existing = dict.TryGetValue("PYTHONPATH", out string? cur) && !string.IsNullOrEmpty(cur)
                    ? cur
                    : (Environment.GetEnvironmentVariable("PYTHONPATH") ?? "");
                dict["PYTHONPATH"] = string.IsNullOrEmpty(existing)
                    ? _pyHookDir
                    : _pyHookDir + Path.PathSeparator + existing;
            }
            if (Directory.Exists(_downfallVocabDir))
            {
                dict["SPIREADVISOR_DOWNFALL_VOCAB_DIR"] = _downfallVocabDir;
            }
            envOverrides = dict;
            Log.Info("Injected Downfall Python hook into Win32ProcessLauncher.Launch envOverrides.");
        }
        catch (Exception e)
        {
            Log.Warn("Win32LaunchPrefix error: " + e.Message);
        }
    }

    private static void BuildStartInfoPostfix(ref ProcessStartInfo? __result)
    {
        if (__result == null)
        {
            return;
        }
        try
        {
            if (Directory.Exists(_pyHookDir))
            {
                string existing = __result.Environment.TryGetValue("PYTHONPATH", out string? cur) && !string.IsNullOrEmpty(cur)
                    ? cur
                    : (Environment.GetEnvironmentVariable("PYTHONPATH") ?? "");
                __result.Environment["PYTHONPATH"] = string.IsNullOrEmpty(existing)
                    ? _pyHookDir
                    : _pyHookDir + Path.PathSeparator + existing;
            }
            if (Directory.Exists(_downfallVocabDir))
            {
                __result.Environment["SPIREADVISOR_DOWNFALL_VOCAB_DIR"] = _downfallVocabDir;
            }
        }
        catch (Exception e)
        {
            Log.Warn("BuildStartInfoPostfix error: " + e.Message);
        }
    }

    private static void GuessCharPostfix(string __0, ref string __result)
    {
        if (!string.IsNullOrEmpty(__result) || string.IsNullOrEmpty(__0))
        {
            return;
        }
        string normalized = __0.Replace("_", "").Replace("-", "");
        foreach (var (keyword, charId) in _modCharacters)
        {
            if (__0.Contains(keyword, StringComparison.OrdinalIgnoreCase) ||
                normalized.Contains(keyword, StringComparison.OrdinalIgnoreCase))
            {
                __result = charId;
                return;
            }
        }
    }
}
