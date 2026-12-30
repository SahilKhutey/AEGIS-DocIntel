// AEGIS-DocIntel Evaluation Client — Self-Extracting Windows x64 Setup Engine
// Compiled with Windows .NET Framework 4.x csc.exe (/platform:x64)
// Zero administrator privileges required; supports --verify, --install-dir, --silent, --no-shortcuts, --uninstall.

using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Security.Cryptography;
using System.Text;
using Microsoft.Win32;

[assembly: AssemblyTitle("AEGIS-DocIntel Evaluation Setup")]
[assembly: AssemblyDescription("Self-extracting Windows x64 installer for AEGIS-DocIntel Evaluation Client")]
[assembly: AssemblyCompany("Sahil Khutey / AEGIS-DocIntel")]
[assembly: AssemblyProduct("AEGIS-DocIntel")]
[assembly: AssemblyCopyright("Copyright (c) 2026 Sahil Khutey")]
[assembly: AssemblyVersion("1.0.0.0")]
[assembly: AssemblyFileVersion("1.0.0.0")]

namespace AegisDocIntel.Setup
{
    internal static class Program
    {
        private const string PayloadResourceName = "AEGIS_PAYLOAD.zip";
        private const string ManifestFileName = ".aegis-install-manifest.txt";
        private const string UninstallRegistryKey = @"Software\Microsoft\Windows\CurrentVersion\Uninstall\AEGIS-DocIntel";
        private const string Publisher = "Sahil Khutey / AEGIS-DocIntel";
        private const string AppUrl = "https://github.com/SahilKhutey/AEGIS-DocIntel";

        private static int Main(string[] args)
        {
            string installDir = Path.Combine(
                Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                "AEGIS-DocIntel"
            );
            bool verifyOnly = false;
            bool uninstall = false;
            bool silent = false;
            bool noShortcuts = false;

            for (int i = 0; i < args.Length; i++)
            {
                string arg = args[i];
                if (string.Equals(arg, "--verify", StringComparison.OrdinalIgnoreCase))
                {
                    verifyOnly = true;
                }
                else if (string.Equals(arg, "--uninstall", StringComparison.OrdinalIgnoreCase))
                {
                    uninstall = true;
                }
                else if (string.Equals(arg, "--silent", StringComparison.OrdinalIgnoreCase))
                {
                    silent = true;
                }
                else if (string.Equals(arg, "--no-shortcuts", StringComparison.OrdinalIgnoreCase))
                {
                    noShortcuts = true;
                }
                else if (string.Equals(arg, "--install-dir", StringComparison.OrdinalIgnoreCase))
                {
                    if (i + 1 >= args.Length)
                    {
                        Console.Error.WriteLine("[!] Missing value for --install-dir");
                        return 2;
                    }
                    installDir = Path.GetFullPath(args[++i]);
                }
                else if (string.Equals(arg, "--help", StringComparison.OrdinalIgnoreCase) || arg == "-h" || arg == "/?")
                {
                    PrintUsage();
                    return 0;
                }
                else
                {
                    Console.Error.WriteLine("[!] Unknown option: " + arg);
                    PrintUsage();
                    return 2;
                }
            }

            try
            {
                if (uninstall)
                {
                    return RunUninstall(installDir, noShortcuts);
                }

                Console.WriteLine("==========================================================");
                Console.WriteLine("  AEGIS-DocIntel Setup v" + PayloadInfo.Version + " (Windows x64)");
                Console.WriteLine("  Publisher: " + Publisher);
                Console.WriteLine("==========================================================");

                byte[] payloadBytes = LoadAndVerifyPayload();
                Console.WriteLine("[+] Embedded payload integrity verified (SHA-256: " + PayloadInfo.Sha256 + ")");
                Console.WriteLine("[+] Payload size: " + payloadBytes.Length + " bytes");

                if (verifyOnly)
                {
                    int count = ValidateZipArchive(payloadBytes);
                    Console.WriteLine("[+] Archive structure verified (" + count + " entries).");
                    return 0;
                }

                if (!silent)
                {
                    Console.WriteLine("Target directory: " + installDir);
                    Console.Write("Proceed with installation? [Y/n]: ");
                    string response = Console.ReadLine();
                    if (!string.IsNullOrEmpty(response) &&
                        !response.Trim().StartsWith("y", StringComparison.OrdinalIgnoreCase))
                    {
                        Console.WriteLine("Installation cancelled.");
                        return 1;
                    }
                }

                return RunInstall(payloadBytes, installDir, noShortcuts);
            }
            catch (Exception ex)
            {
                Console.Error.WriteLine("[!] Setup failed: " + ex.Message);
                return 1;
            }
        }

        private static void PrintUsage()
        {
            Console.WriteLine("Usage: AEGIS-DocIntel-Setup.exe [options]");
            Console.WriteLine("  --verify              Verify embedded payload SHA-256 and ZIP integrity");
            Console.WriteLine("  --install-dir <path>  Override install location (default: %LOCALAPPDATA%\\AEGIS-DocIntel)");
            Console.WriteLine("  --silent              Install without interactive prompts");
            Console.WriteLine("  --no-shortcuts        Skip Start Menu shortcut and Uninstall registry entry");
            Console.WriteLine("  --uninstall           Remove previously installed files using manifest");
        }

        private static byte[] LoadAndVerifyPayload()
        {
            Assembly asm = Assembly.GetExecutingAssembly();
            using (Stream resStream = asm.GetManifestResourceStream(PayloadResourceName))
            {
                if (resStream == null)
                {
                    throw new InvalidDataException("Missing embedded payload resource: " + PayloadResourceName);
                }

                using (MemoryStream ms = new MemoryStream())
                {
                    resStream.CopyTo(ms);
                    byte[] bytes = ms.ToArray();

                    using (SHA256 sha = SHA256.Create())
                    {
                        byte[] digest = sha.ComputeHash(bytes);
                        string hex = BitConverter.ToString(digest).Replace("-", "").ToLowerInvariant();
                        if (!string.Equals(hex, PayloadInfo.Sha256, StringComparison.OrdinalIgnoreCase))
                        {
                            throw new InvalidDataException(
                                "Payload SHA-256 mismatch! Expected " + PayloadInfo.Sha256 + ", got " + hex
                            );
                        }
                    }
                    return bytes;
                }
            }
        }

        private static int ValidateZipArchive(byte[] zipBytes)
        {
            using (MemoryStream ms = new MemoryStream(zipBytes))
            using (ZipArchive archive = new ZipArchive(ms, ZipArchiveMode.Read))
            {
                if (archive.Entries.Count == 0)
                {
                    throw new InvalidDataException("Embedded payload archive is empty.");
                }
                foreach (ZipArchiveEntry entry in archive.Entries)
                {
                    if (entry.FullName.Contains("..") || Path.IsPathRooted(entry.FullName))
                    {
                        throw new InvalidDataException("Unsafe archive entry path: " + entry.FullName);
                    }
                }
                return archive.Entries.Count;
            }
        }

        private static int RunInstall(byte[] zipBytes, string installDir, bool noShortcuts)
        {
            Directory.CreateDirectory(installDir);
            string basePrefix = Path.GetFullPath(installDir);
            if (!basePrefix.EndsWith(Path.DirectorySeparatorChar.ToString()))
            {
                basePrefix += Path.DirectorySeparatorChar;
            }

            List<string> installedFiles = new List<string>();
            const string stripRoot = "AEGIS-DocIntel/";

            using (MemoryStream ms = new MemoryStream(zipBytes))
            using (ZipArchive archive = new ZipArchive(ms, ZipArchiveMode.Read))
            {
                foreach (ZipArchiveEntry entry in archive.Entries)
                {
                    string rel = entry.FullName.Replace('\\', '/');
                    if (rel.StartsWith(stripRoot, StringComparison.Ordinal))
                    {
                        rel = rel.Substring(stripRoot.Length);
                    }
                    if (string.IsNullOrEmpty(rel) || rel.EndsWith("/"))
                    {
                        continue;
                    }

                    string destPath = Path.GetFullPath(Path.Combine(installDir, rel.Replace('/', Path.DirectorySeparatorChar)));
                    if (!destPath.StartsWith(basePrefix, StringComparison.OrdinalIgnoreCase))
                    {
                        throw new InvalidDataException("Blocked path traversal entry in archive: " + entry.FullName);
                    }

                    string parent = Path.GetDirectoryName(destPath);
                    if (!string.IsNullOrEmpty(parent))
                    {
                        Directory.CreateDirectory(parent);
                    }

                    using (Stream src = entry.Open())
                    using (FileStream dst = File.Create(destPath))
                    {
                        src.CopyTo(dst);
                    }
                    installedFiles.Add(destPath);
                }
            }

            string selfCopyPath = Path.Combine(installDir, "AEGIS-DocIntel-Setup.exe");
            string currentExe = Assembly.GetExecutingAssembly().Location;
            if (!string.Equals(Path.GetFullPath(currentExe), Path.GetFullPath(selfCopyPath), StringComparison.OrdinalIgnoreCase))
            {
                File.Copy(currentExe, selfCopyPath, true);
                installedFiles.Add(selfCopyPath);
            }

            string uninstallScriptPath = Path.Combine(installDir, "uninstall.ps1");
            File.WriteAllText(
                uninstallScriptPath,
                "param([switch]$NoShortcuts)\r\n"
                + "$setup = Join-Path $PSScriptRoot 'AEGIS-DocIntel-Setup.exe'\r\n"
                + "$argsList = @('--uninstall', '--install-dir', $PSScriptRoot)\r\n"
                + "if ($NoShortcuts) { $argsList += '--no-shortcuts' }\r\n"
                + "& $setup @argsList\r\n",
                Encoding.UTF8
            );
            installedFiles.Add(uninstallScriptPath);

            string manifestPath = Path.Combine(installDir, ManifestFileName);
            File.WriteAllLines(manifestPath, installedFiles.ToArray(), Encoding.UTF8);

            if (!noShortcuts)
            {
                RegisterUninstallEntry(installDir, selfCopyPath);
                CreateStartMenuShortcut(installDir);
            }

            Console.WriteLine("[+] Installed " + installedFiles.Count + " files to: " + installDir);
            Console.WriteLine("[+] Launch with: " + Path.Combine(installDir, "AEGIS-DocIntel.bat"));
            return 0;
        }

        private static int RunUninstall(string installDir, bool noShortcuts)
        {
            Console.WriteLine("[*] Uninstalling AEGIS-DocIntel from: " + installDir);
            string manifestPath = Path.Combine(installDir, ManifestFileName);
            string basePrefix = Path.GetFullPath(installDir);
            if (!basePrefix.EndsWith(Path.DirectorySeparatorChar.ToString()))
            {
                basePrefix += Path.DirectorySeparatorChar;
            }

            string currentExe = Path.GetFullPath(Assembly.GetExecutingAssembly().Location);
            int removed = 0;

            if (File.Exists(manifestPath))
            {
                string[] lines = File.ReadAllLines(manifestPath, Encoding.UTF8);
                HashSet<string> dirsToCheck = new HashSet<string>(StringComparer.OrdinalIgnoreCase);

                foreach (string raw in lines)
                {
                    string file = raw.Trim();
                    if (string.IsNullOrEmpty(file))
                    {
                        continue;
                    }
                    string full = Path.GetFullPath(file);
                    if (!full.StartsWith(basePrefix, StringComparison.OrdinalIgnoreCase))
                    {
                        continue;
                    }
                    if (string.Equals(full, currentExe, StringComparison.OrdinalIgnoreCase))
                    {
                        // Cannot delete running executable directly on Windows
                        continue;
                    }
                    if (File.Exists(full))
                    {
                        File.Delete(full);
                        removed++;
                    }
                    string parent = Path.GetDirectoryName(full);
                    while (!string.IsNullOrEmpty(parent) && parent.StartsWith(basePrefix, StringComparison.OrdinalIgnoreCase))
                    {
                        dirsToCheck.Add(parent);
                        parent = Path.GetDirectoryName(parent);
                    }
                }

                List<string> sortedDirs = new List<string>(dirsToCheck);
                sortedDirs.Sort((a, b) => b.Length.CompareTo(a.Length));
                foreach (string dir in sortedDirs)
                {
                    if (Directory.Exists(dir) && Directory.GetFileSystemEntries(dir).Length == 0)
                    {
                        Directory.Delete(dir);
                    }
                }

                File.Delete(manifestPath);
            }
            else
            {
                Console.Error.WriteLine("[!] Install manifest not found: " + manifestPath);
                return 1;
            }

            if (!noShortcuts)
            {
                RemoveUninstallEntry();
                RemoveStartMenuShortcut();
            }

            if (Directory.Exists(installDir) && Directory.GetFileSystemEntries(installDir).Length == 0)
            {
                Directory.Delete(installDir);
            }

            Console.WriteLine("[+] Uninstall complete (" + removed + " files removed).");
            return 0;
        }

        private static void RegisterUninstallEntry(string installDir, string setupCopyPath)
        {
            using (RegistryKey key = Registry.CurrentUser.CreateSubKey(UninstallRegistryKey))
            {
                if (key == null)
                {
                    return;
                }
                key.SetValue("DisplayName", "AEGIS-DocIntel Evaluation Client");
                key.SetValue("DisplayVersion", PayloadInfo.Version);
                key.SetValue("Publisher", Publisher);
                key.SetValue("InstallLocation", installDir);
                key.SetValue("URLInfoAbout", AppUrl);
                key.SetValue("DisplayIcon", Path.Combine(installDir, "assets", "icons", "app-icon.ico"));
                key.SetValue("UninstallString", "\"" + setupCopyPath + "\" --uninstall --install-dir \"" + installDir + "\"");
                key.SetValue("NoModify", 1, RegistryValueKind.DWord);
                key.SetValue("NoRepair", 1, RegistryValueKind.DWord);
            }
        }

        private static void RemoveUninstallEntry()
        {
            Registry.CurrentUser.DeleteSubKeyTree(UninstallRegistryKey, false);
        }

        private static void CreateStartMenuShortcut(string installDir)
        {
            string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            string shortcutPath = Path.Combine(programs, "AEGIS-DocIntel.lnk");
            string target = Path.Combine(installDir, "AEGIS-DocIntel.bat");
            string iconPath = Path.Combine(installDir, "assets", "icons", "app-icon.ico");
            string psCmd =
                "$ws = New-Object -ComObject WScript.Shell; "
                + "$s = $ws.CreateShortcut('" + shortcutPath.Replace("'", "''") + "'); "
                + "$s.TargetPath = '" + target.Replace("'", "''") + "'; "
                + "$s.WorkingDirectory = '" + installDir.Replace("'", "''") + "'; "
                + "$s.IconLocation = '" + iconPath.Replace("'", "''") + "'; "
                + "$s.Save()";
            ProcessStartInfo psi = new ProcessStartInfo("powershell.exe", "-NoProfile -ExecutionPolicy Bypass -Command \"" + psCmd + "\"")
            {
                CreateNoWindow = true,
                UseShellExecute = false
            };
            using (Process p = Process.Start(psi))
            {
                if (p != null)
                {
                    p.WaitForExit(10000);
                }
            }
        }

        private static void RemoveStartMenuShortcut()
        {
            string programs = Environment.GetFolderPath(Environment.SpecialFolder.Programs);
            string shortcutPath = Path.Combine(programs, "AEGIS-DocIntel.lnk");
            if (File.Exists(shortcutPath))
            {
                File.Delete(shortcutPath);
            }
        }
    }
}
