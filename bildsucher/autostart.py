"""Bildsucher automatisch starten, wenn die externe Festplatte eingesteckt wird (Windows).

Windows startet Programme von USB-Laufwerken seit Windows 7 nicht mehr von selbst (autorun.inf wird
ignoriert). Deshalb wird pro PC ein kleiner Laufwerks-Wächter (PowerShell) eingerichtet:
- Skript unter %APPDATA%\\Bildsucher\\laufwerk-waechter.ps1
- Start bei der Anmeldung über HKCU\\...\\Run (keine Administratorrechte nötig)
- Er wartet auf das Windows-Ereignis "Laufwerk eingesteckt" (kein Dauer-Abfragen) und startet
  <Laufwerk>\\<Pfad>\\Bildsucher.exe, wenn es die Datei dort gibt.
Abschalten löscht Skript und Run-Eintrag; ein laufender Wächter beendet sich dann von selbst.
"""
import os, sys, subprocess, logging

log = logging.getLogger("bildsucher")

RUN_KEY = r"Software\Microsoft\Windows\CurrentVersion\Run"
RUN_NAME = "Bildsucher Laufwerks-Waechter"

SCRIPT = r"""# Bildsucher: startet Bildsucher.exe, sobald die Festplatte eingesteckt wird.
# Eingerichtet und entfernt über Bildsucher -> Einstellungen.
param([string]$Test)
$ErrorActionPreference = 'SilentlyContinue'
$self = $PSCommandPath
$ziele = Join-Path $PSScriptRoot 'ziele.txt'

function Starte-Bildsucher([string]$lw) {
  if (-not (Test-Path -LiteralPath $ziele)) { return }
  foreach ($rel in Get-Content -LiteralPath $ziele -Encoding UTF8) {
    $rel = $rel.Trim()
    if (-not $rel) { continue }
    $exe = $lw.TrimEnd('\') + $rel
    if (Test-Path -LiteralPath $exe) {
      if (-not (Get-Process -Name 'Bildsucher' -ErrorAction SilentlyContinue)) {
        Start-Process -FilePath $exe -WorkingDirectory (Split-Path -LiteralPath $exe)
      }
      return
    }
  }
}

if ($Test) { Starte-Bildsucher $Test; exit }   # Selbsttest: so tun, als wäre $Test eingesteckt worden
$mutex = New-Object System.Threading.Mutex($false, 'Local\BildsucherLaufwerkWaechter')
if (-not $mutex.WaitOne(0)) { exit }            # läuft schon
Register-WmiEvent -Query 'SELECT * FROM Win32_VolumeChangeEvent WHERE EventType = 2' -SourceIdentifier 'BsLaufwerk' | Out-Null
while (Test-Path -LiteralPath $self) {
  $e = Wait-Event -SourceIdentifier 'BsLaufwerk' -Timeout 60
  if ($e) {
    $lw = [string]$e.SourceEventArgs.NewEvent.DriveName
    Remove-Event -EventIdentifier $e.EventIdentifier
    if ($lw) { Start-Sleep -Seconds 3; Starte-Bildsucher $lw }
  }
}
"""


def _dir():
    return os.path.join(os.environ.get("APPDATA") or os.path.expanduser("~"), "Bildsucher")


def _paths():
    d = _dir()
    return d, os.path.join(d, "laufwerk-waechter.ps1"), os.path.join(d, "ziele.txt")


def exe_location():
    """(Laufwerk, Pfad ohne Laufwerk) der laufenden exe, z. B. ('F:', '\\Bildsucher\\Bildsucher.exe')."""
    exe = os.path.abspath(sys.executable)
    drive, rest = os.path.splitdrive(exe)
    return drive, rest


def home_drive():
    """Laufwerksbuchstabe, von dem die portable exe läuft ('F:'), sonst ''."""
    if not getattr(sys, "frozen", False) or os.name != "nt":
        return ""
    d = exe_location()[0]
    return d.upper() if len(d) == 2 and d[1] == ":" else ""


def _read_targets(f):
    try:
        with open(f, encoding="utf-8-sig") as fh:
            return [l.strip() for l in fh if l.strip()]
    except FileNotFoundError:
        return []


def _run_value():
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
            return winreg.QueryValueEx(k, RUN_NAME)[0]
    except OSError:
        return None


def _cmd(script):
    return f'powershell.exe -NoProfile -ExecutionPolicy Bypass -WindowStyle Hidden -File "{script}"'


def status(rel=None):
    drive = home_drive()
    info = {"supported": os.name == "nt" and bool(drive), "drive": drive,
            "exe": os.path.abspath(sys.executable) if drive else "",
            "system_drive": (os.environ.get("SystemDrive") or "C:").upper(), "on": False}
    if not info["supported"]:
        info["reason"] = ("Nur in der Windows-Version (Bildsucher.exe) verfügbar." if os.name != "nt" or not getattr(sys, "frozen", False)
                          else "Laufwerk nicht erkannt.")
        return info
    info["on_system_drive"] = drive == info["system_drive"]
    _, script, targets = _paths()
    rel = rel or exe_location()[1]
    info["on"] = bool(_run_value()) and os.path.isfile(script) and \
        any(t.lower() == rel.lower() for t in _read_targets(targets))
    return info


def enable(rel=None):
    import winreg
    d, script, targets = _paths()
    os.makedirs(d, exist_ok=True)
    with open(script, "w", encoding="utf-8-sig") as f:   # BOM: Windows PowerShell liest UTF-8 sonst falsch
        f.write(SCRIPT)
    rel = rel or exe_location()[1]
    ts = [t for t in _read_targets(targets) if t.lower() != rel.lower()] + [rel]
    with open(targets, "w", encoding="utf-8-sig") as f:
        f.write("\n".join(ts) + "\n")
    with winreg.CreateKey(winreg.HKEY_CURRENT_USER, RUN_KEY) as k:
        winreg.SetValueEx(k, RUN_NAME, 0, winreg.REG_SZ, _cmd(script))
    # sofort starten (nicht erst nach der nächsten Anmeldung); ein zweiter Wächter beendet sich selbst
    subprocess.Popen(["powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-WindowStyle", "Hidden",
                      "-File", script], creationflags=0x08000000,   # ohne Konsolenfenster
                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
    log.info("Autostart beim Einstecken eingerichtet: %s (%s)", rel, script)
    return status(rel)


def disable(rel=None):
    import winreg
    d, script, targets = _paths()
    rel = rel or exe_location()[1]
    ts = [t for t in _read_targets(targets) if t.lower() != rel.lower()]
    if ts:   # andere Bildsucher-Kopien (z. B. auf einer zweiten Festplatte) bleiben eingerichtet
        with open(targets, "w", encoding="utf-8-sig") as f:
            f.write("\n".join(ts) + "\n")
    else:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY, 0, winreg.KEY_SET_VALUE) as k:
                winreg.DeleteValue(k, RUN_NAME)
        except OSError:
            pass
        for f in (script, targets):
            try:
                os.remove(f)    # laufender Wächter merkt das binnen einer Minute und beendet sich
            except FileNotFoundError:
                pass
    log.info("Autostart beim Einstecken ausgeschaltet")
    return status(rel)
