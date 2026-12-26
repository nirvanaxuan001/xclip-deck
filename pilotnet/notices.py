"""Collect distribution notices from linked Go modules for the plugin ZIP."""
from pathlib import Path
from subprocess import check_output

mods = check_output(["go", "list", "-deps", "-f", "{{if .Module}}{{.Module.Path}} {{.Module.Dir}}{{end}}", "."], text=True)
goroot = Path(check_output(["go", "env", "GOROOT"], text=True).strip())
print("Go runtime and standard library\n", (goroot / "LICENSE").read_text())
for row in sorted(set(mods.splitlines())):
    if not row or row.startswith("xclip.local/"):
        continue
    name, directory = row.split(" ", 1)
    files = sorted(f for f in Path(directory).iterdir() if f.is_file() and
                   f.name.upper().startswith(("LICENSE", "COPYING", "NOTICE", "PATENTS")))
    print("\n", name)
    for file in files:
        print(file.read_text(errors="replace"))
