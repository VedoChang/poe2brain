#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 lifan-builds. poe2brain; Section 7 attribution terms in ATTRIBUTION.md.
# Deterministic POSIX/macOS bootstrap for headless Path of Building 2:
#   - LuaJIT 2.1 (commit 2460b3ff93a1c955de3d62cfc825de7d68dc272e, supporting += / ..=)
#   - starwing/luautf8 0.1.6 (lua-utf8.so)
#   - PathOfBuildingCommunity/PathOfBuilding-PoE2 (MIT)
#
# Target layout under ${POE2BRAIN_CACHE_DIR:-$HOME/.cache/poe2brain}/pob2:
#   bin/luajit
#   bin/lua-utf8.so
#   PathOfBuilding-PoE2/   (git checkout containing src/HeadlessWrapper.lua & runtime/lua/)
#   src -> PathOfBuilding-PoE2/src
#   runtime -> PathOfBuilding-PoE2/runtime
#   manifest.json

set -euo pipefail

FORCE=0
if [ "${1:-}" = "--force" ]; then
  FORCE=1
fi

CACHE_ROOT="${POE2BRAIN_CACHE_DIR:-$HOME/.cache/poe2brain}"
POB2_DIR="${POE2BRAIN_POB2_DIR:-${CACHE_ROOT}/pob2}"
BIN_DIR="${POB2_DIR}/bin"
REPO_DIR="${POB2_DIR}/PathOfBuilding-PoE2"

LUAJIT_COMMIT="2460b3ff93a1c955de3d62cfc825de7d68dc272e"
LUAUTF8_TAG="0.1.6"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DEFAULT_POB2_COMMIT="$(python3 -c 'import pathlib, re, sys; m = re.search(r"POB2_PINNED_COMMIT:\s*str\s*=\s*\"([^\"]+)\"", pathlib.Path(sys.argv[1]).read_text("utf-8")); print(m.group(1) if m else "")' "${SCRIPT_DIR}/../src/poe2brain/config.py" 2>/dev/null || true)"
POB2_PINNED_COMMIT="${POE2BRAIN_POB2_REF:-${DEFAULT_POB2_COMMIT:-97b8e1d340d0a9c004a59573672bf5364e97f62c}}"
POB2_UPSTREAM_URL="https://github.com/PathOfBuildingCommunity/PathOfBuilding-PoE2.git"

SEED_ROOT="${POE2BRAIN_OSS_SEED_DIR:-/tmp/poe2brain-oss}"
SEED_RUNTIME_BIN="${SEED_ROOT}/posix-runtime/bin"
SEED_REPO_DIR="${SEED_ROOT}/PathOfBuilding-PoE2"

smoke_test_runtime() {
  [ -x "${BIN_DIR}/luajit" ] || return 1
  [ -f "${BIN_DIR}/lua-utf8.so" ] || return 1
  LUA_CPATH="${BIN_DIR}/?.so;;" "${BIN_DIR}/luajit" -e '
    local count = 1
    count += 41
    assert(count == 42, "LuaJIT += operator missing")
    local s = "po"
    s ..= "b2"
    assert(s == "pob2", "LuaJIT ..= operator missing")
    local utf8 = require("lua-utf8")
    assert(utf8.len("流放之路2") == 5, "lua-utf8 failed")
    local ffi = require("ffi")
    local z = ffi.load("z")
    ffi.cdef("const char *zlibVersion(void);")
    assert(#ffi.string(z.zlibVersion()) > 0, "zlib FFI failed")
  ' >/dev/null 2>&1
}

mkdir -p "${BIN_DIR}"

# 1. Provision LuaJIT + lua-utf8.so
if [ "${FORCE}" -eq 0 ] && smoke_test_runtime; then
  echo "[bootstrap_pob2] Existing LuaJIT + lua-utf8 runtime verified at ${BIN_DIR}"
elif [ -x "${SEED_RUNTIME_BIN}/luajit" ] && [ -f "${SEED_RUNTIME_BIN}/lua-utf8.so" ]; then
  echo "[bootstrap_pob2] Seeding prebuilt POSIX runtime from ${SEED_RUNTIME_BIN}"
  cp -f "${SEED_RUNTIME_BIN}/luajit" "${BIN_DIR}/luajit"
  cp -f "${SEED_RUNTIME_BIN}/lua-utf8.so" "${BIN_DIR}/lua-utf8.so"
  chmod +x "${BIN_DIR}/luajit"
  if ! smoke_test_runtime; then
    echo "[bootstrap_pob2] Seed runtime failed smoke test; rebuilding from source..."
    FORCE_BUILD=1
  fi
else
  FORCE_BUILD=1
fi

if [ "${FORCE_BUILD:-0}" -eq 1 ]; then
  WORKDIR="$(mktemp -d "${TMPDIR:-/tmp}/poe2brain-luajit.XXXXXX")"
  trap 'rm -rf "${WORKDIR}"' EXIT

  OS_NAME="$(uname -s)"
  ARCH_NAME="$(uname -m)"
  echo "[bootstrap_pob2] Compiling LuaJIT (${LUAJIT_COMMIT:0:10}) + luautf8 (${LUAUTF8_TAG}) on ${OS_NAME}/${ARCH_NAME}..."

  LUAJIT_SRC="${WORKDIR}/luajit-src"
  mkdir -p "${LUAJIT_SRC}"
  curl -fsSL "https://github.com/LuaJIT/LuaJIT/archive/${LUAJIT_COMMIT}.tar.gz" \
    | tar -xz --strip-components=1 -C "${LUAJIT_SRC}"

  if [ "${OS_NAME}" = "Darwin" ]; then
    export MACOSX_DEPLOYMENT_TARGET="${MACOSX_DEPLOYMENT_TARGET:-11.0}"
    JOBS="$(sysctl -n hw.ncpu 2>/dev/null || echo 4)"
  else
    JOBS="$(nproc 2>/dev/null || echo 4)"
  fi

  make -C "${LUAJIT_SRC}/src" -j"${JOBS}" BUILDMODE=static amalg
  cp -f "${LUAJIT_SRC}/src/luajit" "${BIN_DIR}/luajit"
  chmod +x "${BIN_DIR}/luajit"

  LUAUTF8_SRC="${WORKDIR}/luautf8-src"
  mkdir -p "${LUAUTF8_SRC}"
  curl -fsSL "https://github.com/starwing/luautf8/archive/refs/tags/${LUAUTF8_TAG}.tar.gz" \
    | tar -xz --strip-components=1 -C "${LUAUTF8_SRC}"

  CC_BIN="${CC:-cc}"
  if [ "${OS_NAME}" = "Darwin" ]; then
    "${CC_BIN}" -O2 -fPIC -bundle -undefined dynamic_lookup \
      -I"${LUAJIT_SRC}/src" \
      "${LUAUTF8_SRC}/lutf8lib.c" \
      -o "${BIN_DIR}/lua-utf8.so"
  else
    "${CC_BIN}" -O2 -fPIC -shared \
      -I"${LUAJIT_SRC}/src" \
      "${LUAUTF8_SRC}/lutf8lib.c" \
      -o "${BIN_DIR}/lua-utf8.so"
  fi
fi

smoke_test_runtime

# 2. Provision PathOfBuildingCommunity/PathOfBuilding-PoE2 (MIT)
swap_repo_dir() {
  local staged="$1"
  local backup=""
  if [ -e "${REPO_DIR}" ] || [ -L "${REPO_DIR}" ]; then
    backup="$(mktemp -d "${POB2_DIR}/.PathOfBuilding-PoE2.bak.XXXXXX")"
    mv "${REPO_DIR}" "${backup}/repo"
  fi
  if mv "${staged}" "${REPO_DIR}"; then
    if [ -n "${backup}" ]; then
      rm -rf "${backup}"
    fi
  else
    if [ -n "${backup}" ] && [ -e "${backup}/repo" ]; then
      mv "${backup}/repo" "${REPO_DIR}" || true
      rm -rf "${backup}" || true
    fi
    return 1
  fi
}

EXISTING_COMMIT="$(git -C "${REPO_DIR}" rev-parse HEAD 2>/dev/null || true)"
if [ "${FORCE}" -eq 0 ] && [ -f "${REPO_DIR}/src/HeadlessWrapper.lua" ] && [ "${EXISTING_COMMIT}" = "${POB2_PINNED_COMMIT}" ]; then
  echo "[bootstrap_pob2] Existing PathOfBuilding-PoE2 checkout verified at ${REPO_DIR} (${EXISTING_COMMIT:0:10})"
elif [ "${FORCE}" -eq 0 ] && [ -d "${REPO_DIR}/.git" ] \
  && git -C "${REPO_DIR}" fetch --depth 1 origin "${POB2_PINNED_COMMIT}" 2>/dev/null \
  && git -C "${REPO_DIR}" checkout -f --detach FETCH_HEAD 2>/dev/null; then
  echo "[bootstrap_pob2] Updated PathOfBuilding-PoE2 checkout to ${POB2_PINNED_COMMIT:0:10}"
else
  STAGE_PARENT="$(mktemp -d "${POB2_DIR}/.PathOfBuilding-PoE2.stage.XXXXXX")"
  STAGE_REPO="${STAGE_PARENT}/PathOfBuilding-PoE2"
  cleanup_bootstrap_tmp() { rm -rf "${STAGE_PARENT}" "${WORKDIR:-}"; }
  trap cleanup_bootstrap_tmp EXIT

  SEEDED=0
  if [ "${FORCE}" -eq 0 ] && [ -d "${SEED_REPO_DIR}/.git" ] && [ -f "${SEED_REPO_DIR}/src/HeadlessWrapper.lua" ]; then
    SEED_COMMIT="$(git -C "${SEED_REPO_DIR}" rev-parse HEAD 2>/dev/null || true)"
    if [ "${SEED_COMMIT}" = "${POB2_PINNED_COMMIT}" ]; then
      echo "[bootstrap_pob2] Seeding PathOfBuilding-PoE2 checkout from ${SEED_REPO_DIR}"
      if cp -cR "${SEED_REPO_DIR}" "${STAGE_REPO}" 2>/dev/null; then
        :
      else
        cp -a "${SEED_REPO_DIR}" "${STAGE_REPO}"
      fi
      git -C "${STAGE_REPO}" remote set-url origin "${POB2_UPSTREAM_URL}"
      SEEDED=1
    fi
  fi

  if [ "${SEEDED}" -eq 0 ]; then
    echo "[bootstrap_pob2] Cloning PathOfBuilding-PoE2 (${POB2_PINNED_COMMIT:0:10}) from ${POB2_UPSTREAM_URL}"
    git clone --depth 1 --branch dev "${POB2_UPSTREAM_URL}" "${STAGE_REPO}"
    git -C "${STAGE_REPO}" fetch --depth 1 origin "${POB2_PINNED_COMMIT}"
    git -C "${STAGE_REPO}" checkout --detach FETCH_HEAD
  fi

  swap_repo_dir "${STAGE_REPO}"
  rm -rf "${STAGE_PARENT}"
fi

ln -sfn "PathOfBuilding-PoE2/src" "${POB2_DIR}/src"
ln -sfn "PathOfBuilding-PoE2/runtime" "${POB2_DIR}/runtime"

POB2_COMMIT="$(git -C "${REPO_DIR}" rev-parse HEAD)"
cat > "${POB2_DIR}/manifest.json" <<EOF
{
  "luajit_commit": "${LUAJIT_COMMIT}",
  "luautf8_version": "${LUAUTF8_TAG}",
  "pob2_upstream": "${POB2_UPSTREAM_URL}",
  "pob2_license": "MIT",
  "pob2_commit": "${POB2_COMMIT}",
  "pob2_ref": "${POB2_PINNED_COMMIT}",
  "luajit_bin": "${BIN_DIR}/luajit",
  "luautf8_lib": "${BIN_DIR}/lua-utf8.so",
  "pob2_repo_dir": "${REPO_DIR}",
  "pob2_src_dir": "${REPO_DIR}/src"
}
EOF

echo "[bootstrap_pob2] Ready: ${POB2_DIR} (PoB2=${POB2_COMMIT:0:10}, LuaJIT=${LUAJIT_COMMIT:0:10})"
