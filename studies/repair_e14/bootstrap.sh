set -eu
umask 077
export UV_NO_PROGRESS=1
(uv venv --python /usr/bin/python3.12 env && uv pip install --python env/bin/python -r environment.txt && uv pip freeze --python env/bin/python > freeze.txt && cmp environment.txt freeze.txt && touch deps_done) >install.log 2>&1 &
dep=$!
if test "$1" = 32B; then
    python3 -c "import weights, concurrent.futures as cf; weights.models.pop('8B'); pool=cf.ThreadPoolExecutor(12); list(pool.map(weights.fetch,[task for task in weights.tasks() if task[0]=='32B']))" > fetch.log 2>&1
    sha256sum --quiet -c qwen_weights.sha256
else
    python3 model_fetch.py > fetch.log 2>&1
    sha256sum --quiet -c gemma_weights.sha256
fi
touch fetched
wait "$dep"
test -f deps_done
echo "Prepared $1 at $(hostname)"
