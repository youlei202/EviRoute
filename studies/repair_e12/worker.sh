#!/usr/bin/env bash
set -eu
umask 077
export VLLM_USE_FLASHINFER_SAMPLER=0
export CUDA_VISIBLE_DEVICES="$1" CUDA_HOME="$PWD/env/lib/python3.12/site-packages/nvidia/cu13"
export PATH="$CUDA_HOME/bin:$PWD/env/bin:$PATH"
export LD_LIBRARY_PATH="$CUDA_HOME/lib:${LD_LIBRARY_PATH:-}"
export VLLM_CACHE_ROOT="$PWD/vcache-$1"
shift
exec env/bin/python -u infer.py "$@"
