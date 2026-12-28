#!/usr/bin/env bash
set -euo pipefail

usage() {
    cat <<'EOF'
Usage: mt5/install.sh --data-dir DIR [--snapshot FILE] [--compile] [--dry-run]

DIR is the terminal data folder opened by MT5 via File > Open Data Folder.
It must contain MQL5. --compile uses the existing Wine and MetaEditor.
Set MT5_WINE, MT5_WINEPREFIX and MT5_METAEDITOR to override macOS defaults.
EOF
}

fail() { printf 'Error: %s\n' "$*" >&2; exit 1; }

data_dir=
snapshot=
compile=0
dry_run=0
while (($#)); do
    case "$1" in
        --data-dir) (($# >= 2)) || fail 'missing --data-dir value'; data_dir=$2; shift 2 ;;
        --snapshot) (($# >= 2)) || fail 'missing --snapshot value'; snapshot=$2; shift 2 ;;
        --compile) compile=1; shift ;;
        --dry-run) dry_run=1; shift ;;
        -h|--help) usage; exit 0 ;;
        *) fail "unknown argument: $1" ;;
    esac
done

[[ -n "$data_dir" && -d "$data_dir/MQL5" ]] || fail 'choose the terminal data folder containing MQL5'
data_dir=$(cd -- "$data_dir" && pwd -P)
mql_dir="$data_dir/MQL5"
for path in "$mql_dir" "$mql_dir/Indicators" "$mql_dir/Files"; do
    [[ ! -L "$path" ]] || fail "linked installation directory: $path"
    [[ ! -e "$path" || -d "$path" ]] || fail "not a directory: $path"
done

script_dir=$(cd -- "$(dirname -- "$0")" && pwd -P)
name=Stage8MTFVisualizer
source_file="$script_dir/$name.mq5"
[[ -s "$source_file" ]] || fail "indicator source missing: $source_file"
if [[ -n "$snapshot" ]]; then
    [[ -f "$snapshot" && -r "$snapshot" ]] || fail "snapshot not readable: $snapshot"
    header=
    IFS= read -r header < "$snapshot" || [[ -n "$header" ]] || fail 'snapshot is empty'
    [[ "${header%$'\r'}" == 'STAGE8_SNAPSHOT|stage8-snapshot-1.0' ]] \
        || fail 'snapshot does not contain the Stage 8 bridge header'
fi

if ((compile)); then
    wine=${MT5_WINE:-/Applications/MetaTrader 5.app/Contents/SharedSupport/wine/bin/wine}
    prefix=${MT5_WINEPREFIX:-"$HOME/Library/Application Support/net.metaquotes.wine.metatrader5"}
    editor=${MT5_METAEDITOR:-"$prefix/drive_c/Program Files/MetaTrader 5/metaeditor64.exe"}
    [[ -x "$wine" && -d "$prefix" && -f "$editor" ]] || fail 'existing Wine, prefix and MetaEditor are required for --compile'
fi

for path in "$mql_dir/Indicators/$name.mq5" "$mql_dir/Indicators/$name.ex5" "$mql_dir/Files/stage8_mtf_snapshot.txt"; do
    [[ ! -L "$path" ]] || fail "linked destination: $path"
    [[ ! -e "$path" || -f "$path" ]] || fail "not a regular file: $path"
done

printf 'Indicator: %s\n' "$mql_dir/Indicators/$name.mq5"
if ((compile)); then printf 'Compiled indicator: %s\n' "$mql_dir/Indicators/$name.ex5"; fi
if [[ -n "$snapshot" ]]; then printf 'Bridge: %s\n' "$mql_dir/Files/stage8_mtf_snapshot.txt"; fi
if ((dry_run)); then printf 'Dry run complete.\n'; exit 0; fi

install_file() {
    local src=$1 dest=$2 saved temp
    if [[ -f "$dest" ]] && cmp -s "$src" "$dest"; then
        return
    fi
    if [[ -f "$dest" ]]; then
        saved=$(mktemp "$dest.stage8-backup.XXXXXX")
        cp -p "$dest" "$saved"
        printf 'Backup: %s\n' "$saved"
    fi
    temp=$(mktemp "$(dirname -- "$dest")/.stage8-install.XXXXXX")
    if ! { cp "$src" "$temp" && mv -f "$temp" "$dest"; }; then
        rm -f "$temp"
        fail "could not install: $dest"
    fi
}

if ((compile)); then
    # MetaEditor under Wine is more reliable with a space-free compile path.
    stage_dir=$(mktemp -d /tmp/stage8-mt5.XXXXXX)
    trap 'rm -rf -- "$stage_dir"' EXIT
    cp "$source_file" "$stage_dir/$name.mq5"
    staged_source="$(cd -- "$stage_dir" && pwd -P)/$name.mq5"
    win_source="Z:${staged_source//\//\\}"
    # MetaEditor can return a nonzero status even when the build succeeds.
    compiler_status=0
    WINEPREFIX="$prefix" WINEDEBUG=-all "$wine" "$editor" "/compile:$win_source" /log \
        > "$stage_dir/wine.log" 2>&1 || compiler_status=$?
    log="$stage_dir/$name.log"
    if [[ ! -s "$log" ]]; then
        tail -n 12 "$stage_dir/wine.log" >&2
        fail "MetaEditor produced no compilation log (status $compiler_status)"
    fi
    bom=$(od -An -tx1 -N2 "$log" | tr -d ' \n')
    case "$bom" in
        fffe|feff) iconv -f UTF-16 -t UTF-8 "$log" > "$stage_dir/compile.txt" ;;
        *) cp "$log" "$stage_dir/compile.txt" ;;
    esac
    tail -n 12 "$stage_dir/compile.txt"
    if ! grep -Eq 'Result:[[:space:]]+0 errors([,[:space:]]|$)' "$stage_dir/compile.txt" \
        || [[ ! -s "$stage_dir/$name.ex5" ]]; then
        fail 'compilation did not produce a verified EX5'
    fi
fi

mkdir -p "$mql_dir/Indicators"
install_file "$source_file" "$mql_dir/Indicators/$name.mq5"
if ((compile)); then install_file "$stage_dir/$name.ex5" "$mql_dir/Indicators/$name.ex5"; fi
if [[ -n "$snapshot" ]]; then
    mkdir -p "$mql_dir/Files"
    install_file "$snapshot" "$mql_dir/Files/stage8_mtf_snapshot.txt"
fi
if ((!compile)); then printf 'Compile the installed MQ5 in MetaEditor (F7).\n'; fi
