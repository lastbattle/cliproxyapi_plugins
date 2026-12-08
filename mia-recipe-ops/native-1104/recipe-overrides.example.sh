# Native recipe: MiaAI-Lab/GLM-5.3-Flash-DGX-Sparks-1104
# Current profile: 2026-12-05, recipe 6c55c20, TensorFold native 1.3.0.
# Copy to its scripts/local.sh; cached paths must contain regular, resolved files.
# Set WORKER_SSH_TARGET and FABRIC_PEER_ADDRESS in the private recipe environment.
WORKER_SSH_TARGET=${WORKER_SSH_TARGET:?Set WORKER_SSH_TARGET to WORKER_USER@WORKER_ADDRESS}
WORKER=${WORKER_SSH_TARGET}
FABRIC_PEER=${FABRIC_PEER_ADDRESS:?Set FABRIC_PEER_ADDRESS to the worker fabric address}
PORT=8888
SERVED_NAME=GLM-5.3-Flash-EXL3
MODEL_SOURCE=local
# ABLIT is the download selector. Explicit local MODEL_ID/DIR select Ablit here.
ABLIT=0
MODEL_ID=Mia-AiLab/GLM-5.3-Flash-EXL3-4bpw-TensorFold-Ablit
MODEL_REVISION=57edefd2f5d9b371c8345883304d5af68b52fa24
MODEL_DIR=${HOME}/.cache/glm1104-local/model-ablit
DFLASH2_DIR=${HOME}/.cache/glm1104-local/dflash2
WORKER_WEIGHTS=check
CONTEXT=548000
CONTEXT_RETRY=0
PARALLEL=3
MAX_TOKENS=32768
DENSE=q8
HEAD=q8
HOST_CACHE_GIB=0
LEARN_GIB=0
SERVE_EXTRA_ARGS='--max-inflight 9 --loop-guard --dashboard'
DOCKER_BUILD_FLAGS='--build-arg ZIG_JOBS=2'
# No old MEMORY_RESERVE_GIB=15, KV_POOL_GIB=9 or TF_GLM_KEPT_BYTES_GIB=2.
# Native defaults: 6.5 GiB reserve, CACHE_FIRST=1, PROMPT_CACHE_GIB=5.
# GLM disk conversation restore is unsupported by the pinned native 1.3.0 stack.
