#!/usr/bin/env bash
# Wird von setup_server.sh und init_project.sh per `source` eingebunden.
# Stellt sicher, dass uv installiert ist und die Projekt-venv existiert, und
# startet dann `manage` — alles Weitere erledigt clawmachine_manage/.
#
# Henne-Ei: `manage` setzt uv voraus, auf einem frischen Rechner/Raspberry Pi
# gibt es uv aber noch nicht. Deshalb bleibt genau dieser Schritt in Bash.

repository_root_directory="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
uv_installer_url="https://astral.sh/uv/install.sh"

print_info() {
    printf '\n==> %s\n' "$1"
}

# Befehle als normaler Benutzer ausführen, auch wenn das Skript per sudo läuft —
# sonst gehören uv und .venv danach root.
run_as_invoking_user() {
    if [[ "$EUID" -eq 0 && -n "${SUDO_USER:-}" ]]; then
        sudo -u "$SUDO_USER" -H "$@"
    else
        "$@"
    fi
}

find_uv_executable() {
    local invoking_user_home="$HOME"
    if [[ "$EUID" -eq 0 && -n "${SUDO_USER:-}" ]]; then
        invoking_user_home="$(getent passwd "$SUDO_USER" | cut -d: -f6)"
    fi
    for candidate in "$(command -v uv 2>/dev/null || true)" \
                     "$invoking_user_home/.local/bin/uv" \
                     "$invoking_user_home/.cargo/bin/uv"; do
        if [[ -n "$candidate" && -x "$candidate" ]]; then
            printf '%s\n' "$candidate"
            return 0
        fi
    done
    return 1
}

ensure_uv_installed() {
    if find_uv_executable >/dev/null; then
        printf 'uv vorhanden: %s\n' "$(find_uv_executable)"
        return 0
    fi

    print_info "Installiere uv"
    if ! command -v curl >/dev/null 2>&1; then
        if command -v apt-get >/dev/null 2>&1; then
            if [[ "$EUID" -eq 0 ]]; then apt-get install -y curl; else sudo apt-get install -y curl; fi
        else
            printf 'Fehler: curl fehlt. Bitte uv manuell installieren: https://docs.astral.sh/uv/\n' >&2
            exit 1
        fi
    fi
    run_as_invoking_user sh -c "curl -LsSf $uv_installer_url | sh"

    if ! find_uv_executable >/dev/null; then
        printf 'Fehler: uv nach der Installation nicht gefunden.\n' >&2
        exit 1
    fi
}

# Startet `manage <argumente>` mit der Projekt-venv (legt sie per uv sync an).
run_manage() {
    local uv_executable
    uv_executable="$(find_uv_executable)"

    print_info "Python-Abhängigkeiten installieren (uv sync)"
    (cd "$repository_root_directory" && run_as_invoking_user "$uv_executable" sync)

    cd "$repository_root_directory"
    if [[ "$EUID" -eq 0 ]]; then
        exec "$repository_root_directory/.venv/bin/python" -m clawmachine_manage "$@"
    fi
    exec "$uv_executable" run manage "$@"
}
