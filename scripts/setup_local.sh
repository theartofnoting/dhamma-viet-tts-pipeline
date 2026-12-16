#!/usr/bin/env bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/.." && pwd)"
VENV_DIR="${REPO_ROOT}/.venv"
CIT_DIR="${CIT_VOICE_STUDIO_DIR:-${REPO_ROOT}/.vendor/cit-voice-studio}"

echo "== Checking prerequisites =="
command -v python3 >/dev/null 2>&1 || { echo "ERROR: python3 is required (3.10-3.12 recommended)."; exit 1; }
command -v ffmpeg >/dev/null 2>&1 || { echo "ERROR: ffmpeg is required on PATH (brew install ffmpeg / apt install ffmpeg)."; exit 1; }
command -v ffprobe >/dev/null 2>&1 || { echo "ERROR: ffprobe is required on PATH."; exit 1; }
command -v git >/dev/null 2>&1 || { echo "ERROR: git is required on PATH."; exit 1; }

if [[ ! -d "${CIT_DIR}/.git" ]]; then
  echo "== Cloning Cuongyd196/cit-voice-studio into ${CIT_DIR} =="
  mkdir -p "$(dirname "${CIT_DIR}")"
  git clone --depth 1 https://github.com/Cuongyd196/cit-voice-studio.git "${CIT_DIR}"
else
  echo "== Updating existing cit-voice-studio at ${CIT_DIR} =="
  git -C "${CIT_DIR}" pull --ff-only || true
fi

if [[ ! -d "${VENV_DIR}" ]]; then
  echo "== Creating Python virtual environment at ${VENV_DIR} =="
  python3 -m venv "${VENV_DIR}"
fi

echo "== Installing pinned CPU dependencies (tokenizers==0.22.2) =="
"${VENV_DIR}/bin/python" -m pip install --upgrade pip
"${VENV_DIR}/bin/pip" install -r "${REPO_ROOT}/requirements-cpu.txt"

echo "== Verifying CIT Voice Studio + sea-g2p + unit tests =="
PYTHONPATH="${REPO_ROOT}:${CIT_DIR}/src" "${VENV_DIR}/bin/python" -c "
import tokenizers
from sea_g2p import Normalizer
from vieneu_utils.pronunciation import PronunciationDict
print('tokenizers:', tokenizers.__version__, 'has encode:', hasattr(tokenizers.Tokenizer, 'encode'))
print('sea-g2p & PronunciationDict OK')
"
"${VENV_DIR}/bin/python" -m unittest discover -s "${REPO_ROOT}/tests" -v

echo ""
echo "Setup complete! Next step:"
echo "  .venv/bin/python -m pipeline.run_pipeline --content-repo ../dhamma_content --talks 1.004 --validate-only"
