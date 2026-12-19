#!/usr/bin/env bash
# Verificación rápida (~20 s) para el hook Stop y para usar tras cada cambio.
#   bash scripts/check.sh           compila, contratos, propiedades y diferencial
#   bash scripts/check.sh --full    además, tests/verificar.sh completo (= CI, ~3,5 min)
# Sin red y sin credenciales. Sale con código distinto de 0 si algo falla.
# A diferencia de tests/verificar.sh, aquí NO se omite el diferencial: si falta la base, falla.
set -u
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
BASE_REF="${BASE_REF:-origin/main}"
export BASE_REF
fallos=0
paso() { echo "== $1" >&2; }

if ! git rev-parse --verify -q "$BASE_REF^{commit}" >/dev/null; then
  git fetch -q --depth=50 origin main 2>/dev/null || true
  git rev-parse --verify -q "$BASE_REF^{commit}" >/dev/null || {
    echo "No existe la versión base '$BASE_REF': sin ella el diferencial no compara nada. Corre: git fetch origin main" >&2
    exit 1
  }
fi

paso "compilar"
$PY -m py_compile ./*.py tests/*.py tests/acceptance/*.py || fallos=$((fallos+1))

paso "contratos (tests/acceptance)"
$PY -m pytest tests/acceptance -q -p no:cacheprovider || fallos=$((fallos+1))

paso "propiedades"
$PY -m pytest tests/test_propiedades.py -q -p no:cacheprovider || fallos=$((fallos+1))

paso "diferencial contra $BASE_REF"
salida="$($PY -m pytest tests/test_diferencial.py -q -p no:cacheprovider -rs 2>&1)"; rc=$?
echo "$salida" | tail -25 >&2
[ "$rc" -eq 0 ] || fallos=$((fallos+1))
if echo "$salida" | grep -qi "skipped"; then echo "El diferencial se OMITIÓ: eso no cuenta como verde." >&2; fallos=$((fallos+1)); fi

if [ "${1:-}" = "--full" ]; then
  paso "verificación completa (tests/verificar.sh)"
  bash tests/verificar.sh || fallos=$((fallos+1))
fi

if [ "$fallos" -eq 0 ]; then echo "CHECK OK" >&2; else echo "CHECK: $fallos bloque(s) fallido(s)" >&2; fi
exit "$fallos"
