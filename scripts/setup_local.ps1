$ErrorActionPreference = "Stop"

$ScriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$RepoRoot = Resolve-Path (Join-Path $ScriptDir "..")
$VenvDir = Join-Path $RepoRoot ".venv"
$CitDir = if ($env:CIT_VOICE_STUDIO_DIR) { $env:CIT_VOICE_STUDIO_DIR } else { Join-Path $RepoRoot ".vendor\cit-voice-studio" }

Write-Host "== Checking prerequisites =="
foreach ($cmd in @("python", "ffmpeg", "ffprobe", "git")) {
    if (-not (Get-Command $cmd -ErrorAction SilentlyContinue)) {
        throw "ERROR: '$cmd' is required on PATH. Install via winget before retrying."
    }
}

if (-not (Test-Path (Join-Path $CitDir ".git"))) {
    Write-Host "== Cloning Cuongyd196/cit-voice-studio into $CitDir =="
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $CitDir) | Out-Null
    git clone --depth 1 https://github.com/Cuongyd196/cit-voice-studio.git $CitDir
} else {
    Write-Host "== Updating existing cit-voice-studio at $CitDir =="
    git -C $CitDir pull --ff-only
}

if (-not (Test-Path $VenvDir)) {
    Write-Host "== Creating Python virtual environment at $VenvDir =="
    python -m venv $VenvDir
}

$VenvPy = Join-Path $VenvDir "Scripts\python.exe"
$VenvPip = Join-Path $VenvDir "Scripts\pip.exe"

Write-Host "== Installing pinned CPU dependencies (tokenizers==0.22.2) =="
& $VenvPy -m pip install --upgrade pip
& $VenvPip install -r (Join-Path $RepoRoot "requirements-cpu.txt")

Write-Host "== Verifying CIT Voice Studio + sea-g2p + unit tests =="
$env:PYTHONPATH = "$RepoRoot;$CitDir\src"
& $VenvPy -c "import tokenizers; from sea_g2p import Normalizer; from vieneu_utils.pronunciation import PronunciationDict; print('tokenizers:', tokenizers.__version__, 'has encode:', hasattr(tokenizers.Tokenizer, 'encode')); print('OK')"
& $VenvPy -m unittest discover -s (Join-Path $RepoRoot "tests") -v

Write-Host ""
Write-Host "Setup complete! Next step:"
Write-Host "  .\.venv\Scripts\python.exe -m pipeline.run_pipeline --content-repo ..\dhamma_content --talks 1.004 --validate-only"
