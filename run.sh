#!/usr/bin/env bash
# PlaneSight launcher for Linux and macOS.
# Makes sure Python 3.10+, pip and tkinter exist (offering to install them with your package
# manager), then runs run.py, which installs the Python libraries automatically.
#
#   ./run.sh                 open the GUI
#   ./run.sh scan img.png    headless commands work too
#   PLANESIGHT_YES=1 ./run.sh install everything without asking
set -u
cd "$(dirname "$(readlink -f "$0" 2>/dev/null || echo "$0")")" || exit 1

py_ok() {
  command -v "$1" >/dev/null 2>&1 &&
    "$1" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)' >/dev/null 2>&1
}
find_python() {
  for candidate in python3 python; do
    if py_ok "$candidate"; then echo "$candidate"; return 0; fi
  done
  return 1
}

SUDO=""
if [ "$(id -u)" -ne 0 ] && command -v sudo >/dev/null 2>&1; then SUDO="sudo"; fi

detect_pm() {
  for pm in apt-get dnf pacman zypper brew; do
    if command -v "$pm" >/dev/null 2>&1; then echo "$pm"; return; fi
  done
}

pkgs_for() { # pkgs_for <python|tk|pip>
  case "$(detect_pm):$1" in
    apt-get:python) echo python3 python3-pip python3-venv ;;
    apt-get:tk)     echo python3-tk ;;
    apt-get:pip)    echo python3-pip python3-venv ;;
    dnf:python)     echo python3 python3-pip ;;
    dnf:tk)         echo python3-tkinter ;;
    dnf:pip)        echo python3-pip ;;
    pacman:python)  echo python python-pip ;;
    pacman:tk)      echo tk ;;
    pacman:pip)     echo python-pip ;;
    zypper:python)  echo python3 python3-pip ;;
    zypper:tk)      echo python3-tk ;;
    zypper:pip)     echo python3-pip ;;
    brew:python)    echo python@3.12 ;;
    brew:tk)        echo python-tk ;;
    brew:pip)       echo ;;
  esac
}

install_pkgs() { # install_pkgs <why> <packages...>
  local why="$1"; shift
  local pm; pm="$(detect_pm)"
  if [ -z "$pm" ] || [ "$#" -eq 0 ]; then
    echo "PlaneSight needs $why, and no supported package manager was found. Please install it manually."
    return 1
  fi
  echo "PlaneSight needs $why. This will run: ${SUDO:+$SUDO }$pm install $*"
  if [ "${PLANESIGHT_YES:-}" != "1" ]; then
    if [ -t 0 ]; then
      read -r -p "Proceed? [y/N] " answer
      case "$answer" in y | Y | yes | YES) ;; *) echo "Skipped."; return 1 ;; esac
    else
      echo "Not interactive - re-run with PLANESIGHT_YES=1 to allow it."
      return 1
    fi
  fi
  case "$pm" in
    apt-get) $SUDO apt-get update && $SUDO apt-get install -y "$@" ;;
    dnf)     $SUDO dnf install -y "$@" ;;
    pacman)  $SUDO pacman -S --noconfirm "$@" ;;
    zypper)  $SUDO zypper --non-interactive install "$@" ;;
    brew)    brew install "$@" ;;
  esac
}

# Does this invocation open the GUI (as opposed to a headless sub-command)?
WANTS_GUI=1
case "${1:-}" in
  scan | decode | encode | planes | check | install-tools | --install-tools | -h | --help | --version)
    WANTS_GUI=0 ;;
esac

PY="$(find_python)" || {
  # shellcheck disable=SC2046
  install_pkgs "Python 3.10 or newer" $(pkgs_for python) || exit 1
  PY="$(find_python)" || { echo "Python 3.10+ is still missing."; exit 1; }
}

can_make_venv() {
  local tmp; tmp="$(mktemp -d)" || return 1
  "$PY" -m venv "$tmp/v" >/dev/null 2>&1; local rc=$?
  rm -rf "$tmp"
  return $rc
}

if ! "$PY" -c "import numpy, PIL" >/dev/null 2>&1; then
  # Modern distros refuse system-wide pip installs (PEP 668), so a private virtual
  # environment is needed - make sure both pip and the venv module are available.
  if ! "$PY" -m pip --version >/dev/null 2>&1 || ! can_make_venv; then
    # shellcheck disable=SC2046
    install_pkgs "pip and venv (to install numpy and Pillow)" $(pkgs_for pip) || true
  fi
fi

if [ "$WANTS_GUI" -eq 1 ] && ! "$PY" -c "import tkinter" >/dev/null 2>&1; then
  # shellcheck disable=SC2046
  install_pkgs "tkinter (the GUI toolkit)" $(pkgs_for tk) || exit 1
fi

exec "$PY" run.py "$@"
