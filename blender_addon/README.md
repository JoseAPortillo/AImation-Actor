# Packaging AImation Transpose

The extension uses the application's canonical pure-Python FBX writer. Stage an
extension tree first so the writer, domain models, and read bridge are bundled
under `_shared`:

```powershell
.\.venv\Scripts\python.exe blender_addon\package_extension.py `
    --destination "$env:LOCALAPPDATA\Temp\aimation-transpose-stage"
New-Item -ItemType Directory -Force `
    "$env:LOCALAPPDATA\Temp\aimation-transpose-dist" | Out-Null
& "C:\Program Files\Blender Foundation\Blender 5.2\blender.exe" --factory-startup `
    --command extension build `
    --source-dir "$env:LOCALAPPDATA\Temp\aimation-transpose-stage" `
    --output-dir "$env:LOCALAPPDATA\Temp\aimation-transpose-dist"
```

The destination must be new or empty. The staged package contains byte-for-byte
copies of the application writer modules; do not install the unstaged source
folder, because its export button cannot load the shared writer without that
bundle.
