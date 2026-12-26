#!/bin/zsh
# Run only inside scripts.learning_lab.session. All resources share that owner.
set -eu
[[ -n ${PERSEA_PYTEST_LAB_ROOT:-} && ${LEARNING_LAB_TEST:-} == 1 ]] || {
  print -u2 'Start this script through scripts.learning_lab.session'
  exit 1
}
export AC57_INSTANCE=ac57-tests
export LIBRARY_URL=http://127.0.0.1:19671
typeset -a owned_pids=()
cleanup() {
  local pid
  for pid in $owned_pids; do kill -TERM $pid 2>/dev/null || true; done
  for pid in $owned_pids; do wait $pid 2>/dev/null || true; done
}
trap cleanup EXIT
wait_http() {
  local url=$1 pid=$2
  local deadline=$(( SECONDS + 240 ))
  while ! curl --silent --fail --max-time 5 "$url" >/dev/null; do
    kill -0 $pid 2>/dev/null || { print -u2 'Service exited'; return 1; }
    (( SECONDS < deadline )) || { print -u2 'Service readiness timed out'; return 1; }
    sleep 1
  done
}
python=.venv/bin/python
"$python" -B -m scripts.learning_lab.library --instance "$AC57_INSTANCE" --serve --port 19671 &
owned_pids+=($!)
wait_http "$LIBRARY_URL/openapi.json" $owned_pids[-1]
"$python" -B -m scripts.learning_lab.library --instance "$AC57_INSTANCE"
"$python" -B -m scripts.learning_lab.ac57_fixture
"$python" -B -m scripts.learning_lab.web --instance "$AC57_INSTANCE" --port 19670 &
owned_pids+=($!)
wait_http http://127.0.0.1:19670/health/ready $owned_pids[-1]
node apps/courses-web/tests/ac57-live.mjs
print -n 'Публичный ID предпросмотра: '
read -r preview
[[ $preview == personal-* ]] || { print -u2 'Invalid preview ID'; exit 1; }
"$python" -B -m scripts.learning_lab.ac57_recovery "$preview"
LAB_PREVIEW_ID="$preview" node apps/courses-web/tests/ac57-live.mjs
print 'Проверка завершена. Для удаления тестовой среды нажмите Enter.'
read -r _
