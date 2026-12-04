#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$HOME/.local/share/gamesub-song-lyrics-20261203"
libroot=/home/em/miniconda3/envs/vllm/lib/python3.10/site-packages/nvidia
export LD_LIBRARY_PATH="$(printf '%s:' "$libroot"/*/lib)/usr/local/cuda/lib64${LD_LIBRARY_PATH:+:$LD_LIBRARY_PATH}"
export OMP_NUM_THREADS=4 OPENBLAS_NUM_THREADS=4 PYTHONUNBUFFERED=1
env/bin/python -u proofread/correct_batch.py --short > proofread/short.log 2>&1
env/bin/python -u proofread/promote_local.py --short > proofread/short-promote.log 2>&1
env/bin/python -u proofread/correct_verify_batch.py > proofread/short-verify.log 2>&1
