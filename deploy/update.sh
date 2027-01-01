#!/usr/bin/env bash
set -Eeuo pipefail
umask 077
export LC_ALL=C GIT_TERMINAL_PROMPT=0 GIT_OPTIONAL_LOCKS=0

readonly PROJECT=/opt/mc-qq-auth BACKUPS=/opt/mc-qq-auth-backups
readonly REPO=FireflyTornado/MC-QQ-Tools LEGACY_REPO=FireflyTornado/MC-qq-auth-BF656
readonly API=mc-qq-api.service BOT=mc-qq-bot.service
readonly DB="$PROJECT/bot/data/auth.db" PYTHON="$PROJECT/bot/.venv/bin/python"
readonly -a PROTECTED=(bot/.env napcat/.env bot/data napcat/data bot/.venv napcat/compose.override.yaml napcat/compose.override.yml)
mode=check
local_only=0
phase=preflight
head= target= scratch= incomplete_backup= verified_backup=
declare -a attempted_starts=()

log() { printf '%s\n' "$*"; }
die() { printf 'ERROR: %s\n' "$*" >&2; exit 1; }
repo_git() { git -c core.hooksPath=/dev/null -c core.fsmonitor=false "$@"; }

finish() {
    local status=$1 i
    trap - EXIT
    set +e
    if (( status != 0 )) && [[ $mode == apply ]]; then
        printf 'Upgrade stopped in phase %s. Previous=%s target=%s.\n' \
            "$phase" "$head" "$target" >&2
        if [[ -n $verified_backup ]]; then
            printf 'Latest verified backup: %s\n' "$verified_backup" >&2
        fi
        for ((i=${#attempted_starts[@]}-1; i>=0; i--)); do
            if ! systemctl stop "${attempted_starts[i]}" >/dev/null 2>&1; then
                printf 'Confirm %s is stopped before recovery.\n' "${attempted_starts[i]}" >&2
            fi
        done
        case $phase in
            preflight|wheel-download|backup) log 'Source and services have not been changed.' ;;
            stop|offline-backup) log 'Source is unchanged. Check stopped services before restarting.' ;;
            git-update) log 'Inspect HEAD and worktree before restarting. Services stopped by this run stay stopped.' ;;
            dependencies) log 'Source was updated. Verify or rebuild the virtual environment before restarting.' ;;
            migration) log 'Source was updated. Check the database version and verified backup before restarting.' ;;
            restart|health) log 'Review service status, effective units and logs locally before restarting.' ;;
        esac
        log 'See docs/deployment.md for manual recovery. No source or database rollback was attempted.'
    fi
    if [[ -n $incomplete_backup && $incomplete_backup == "$BACKUPS"/auth-*.db ]]; then
        rm -f -- "$incomplete_backup"
    fi
    if [[ -n $scratch && $scratch == /tmp/mc-qq-tools-update.* && -d $scratch && ! -L $scratch ]]; then
        rm -rf -- "$scratch"
    fi
    exit "$status"
}

usage() {
    log 'Usage: bash deploy/update.sh [--check [--local] | --apply <commit-sha>]'
}

case ${1-} in
    '') (( $# == 0 )) || die 'Invalid arguments.' ;;
    --check)
        if [[ ${2-} == --local && $# == 2 ]]; then local_only=1
        elif (( $# != 1 )); then die 'Invalid check arguments.'
        fi
        ;;
    --apply)
        [[ $# == 2 && $2 =~ ^[0-9a-fA-F]{7,40}$ ]] || die 'Specify a 7 to 40 digit hexadecimal commit SHA.'
        mode=apply
        requested=${2,,}
        ;;
    -h|--help) usage; exit 0 ;;
    *) usage >&2; exit 1 ;;
esac
trap 'finish "$?"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
trap 'exit 129' HUP

for command in git id flock systemctl docker timeout; do
    command -v "$command" >/dev/null || die "Missing command: $command"
done
if [[ $mode == apply ]]; then
    [[ $(id -u) == 0 ]] || die 'Apply requires root privileges.'
    for command in curl ss awk journalctl stat install mktemp date mkdir rm sleep; do
        command -v "$command" >/dev/null || die "Missing command: $command"
    done
fi
# Keep Git bound to this physical checkout and its ordinary index.
for variable in GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_COMMON_DIR GIT_NAMESPACE \
    GIT_OBJECT_DIRECTORY GIT_ALTERNATE_OBJECT_DIRECTORIES GIT_CONFIG_PARAMETERS GIT_CONFIG_COUNT GIT_CONFIG; do
    [[ ! -v $variable ]] || die "Unset Git override: $variable"
done
[[ $(pwd -P) == "$PROJECT" && -d .git && ! -L .git ]] || die "Run from $PROJECT."
worktree=$(repo_git rev-parse --show-toplevel) || die 'Unable to identify Git worktree.'
[[ $(cd -- "$worktree" && pwd -P) == "$PROJECT" ]] || die 'Unexpected Git worktree.'
exec {lock_fd}<.git
flock -n "$lock_fd" || die 'Another upgrade or check holds the repository lock.'
[[ $(repo_git symbolic-ref --quiet --short HEAD) == main ]] || die 'Expected branch main.'
[[ $(repo_git rev-parse --abbrev-ref --symbolic-full-name '@{upstream}') == origin/main ]] ||
    die 'Expected main to track origin/main.'
head=$(repo_git rev-parse --verify HEAD)
expected_origin() {
    local address=$1 repo
    for repo in "$REPO" "$LEGACY_REPO"; do
        case "$address" in
            "https://github.com/$repo"|"https://github.com/$repo.git"|"git@github.com:$repo"|"git@github.com:$repo.git"| \
            "ssh://git@github.com:$repo"|"ssh://git@github.com:$repo.git") return 0 ;;
        esac
    done
    return 1
}
origin=$(repo_git remote get-url --all origin)
expected_origin "$origin" || die 'Origin is not the expected GitHub repository.'
log "Worktree $PROJECT, main $head, origin $origin."
clean_worktree() {
    local marker changes flags line path shown=0
    for marker in MERGE_HEAD CHERRY_PICK_HEAD REVERT_HEAD rebase-merge rebase-apply sequencer; do
        [[ ! -e .git/$marker && ! -L .git/$marker ]] || die 'An unfinished Git operation exists.'
    done
    flags=$(repo_git ls-files -v) || die 'Unable to inspect index flags.'
    if [[ $flags =~ (^|$'\n')[a-zS]\  ]]; then
        die 'Index contains assume-unchanged or skip-worktree entries.'
    fi
    # Do not enumerate private runtime trees if their ignore rules were lost.
    [[ -s .gitignore && ! -L .gitignore ]] ||
        die 'Missing or empty .gitignore. Inspect git diff HEAD -- .gitignore before restoring it.'
    if ! repo_git diff --quiet HEAD -- .gitignore; then
        log 'WARNING: .gitignore changed. Review git diff HEAD -- .gitignore before handling untracked files.'
    fi
    changes=$(repo_git status --porcelain=v1 --untracked-files=normal --no-renames) || die 'Unable to inspect worktree.'
    if [[ -n $changes ]]; then
        log 'Local changes (up to 20 entries; untracked directories collapsed):'
        while IFS= read -r line; do
            path=${line:3}
            if (( shown < 20 )); then
                printf '  %s\n' "$line"
                if [[ $line != '?? '* && -f $path && ! -s $path ]]; then
                    log '    WARNING: tracked file is empty.'
                fi
                shown=$((shown + 1))
            fi
        done <<< "$changes"
        repo_git status --porcelain=v1 --untracked-files=all --no-renames |
            awk '/^\?\? / {n++; p=substr($0,4); split(p,a,"/"); d=(index(p,"/") ? a[1]"/" : "(root)"); count[d]++}
                 END {print "Untracked files:",n+0; for (d in count) if (++i<=20) print "  "d,count[d]}'
        if [[ $changes == *'?? plugins/'* ]]; then
            log 'Untracked plugin sources may conflict with incoming paths. Keep manual packages outside the checkout.'
        fi
        log 'Review git diff --stat HEAD. Back up local files outside the checkout before retrying.'
        die 'Worktree has local modifications or non-ignored untracked files.'
    fi
}
clean_worktree
tracked=$(repo_git ls-files -- "${PROTECTED[@]}")
[[ -z $tracked ]] || die 'A protected runtime path is tracked in Git.'

for path in bot napcat napcat/data bot/.venv; do
    [[ -d $path && ! -L $path ]] || die "Expected a real directory: $path"
done
for path in bot/.env napcat/.env; do
    [[ -f $path && -s $path && ! -L $path && -r $path ]] || die "Missing, empty or unsafe runtime file: $path"
done
[[ -x $PYTHON ]] || die 'Production virtual environment interpreter is unavailable.'
unit_component_modes() {
    local unit=$1 modes
    modes=$("$PYTHON" -I -B deploy/service_auth_mode.py "$unit" 2>/dev/null) || return 1
    [[ $modes =~ ^[01]\ [01]$ ]] || return 1
    printf '%s\n' "$modes"
}
shared_component_modes() {
    local api_modes bot_modes api_auth api_sudo bot_auth bot_sudo
    api_modes=$(unit_component_modes "$API") || die "Unable to determine component modes for $API."
    bot_modes=$(unit_component_modes "$BOT") || die "Unable to determine component modes for $BOT."
    read -r api_auth api_sudo <<< "$api_modes"
    read -r bot_auth bot_sudo <<< "$bot_modes"
    [[ $api_auth == "$bot_auth" ]] || die "MC_AUTH_ENABLED differs between $API ($api_auth) and $BOT ($bot_auth)."
    [[ $api_sudo == "$bot_sudo" ]] || die "Sudo enablement differs between $API ($api_sudo) and $BOT ($bot_sudo)."
    printf '%s\n' "$api_modes"
}
component_modes=$(shared_component_modes) || exit 1
read -r auth_enabled sudo_enabled <<< "$component_modes"
if (( auth_enabled )); then
    command -v sqlite3 >/dev/null || die 'Missing command: sqlite3'
    [[ -d bot/data && ! -L bot/data ]] || die 'Expected a real directory: bot/data'
    [[ -f $DB && -s $DB && ! -L $DB && -r $DB ]] || die 'Missing, empty or unsafe runtime file: bot/data/auth.db'
    for path in "$DB-wal" "$DB-shm" "$DB-journal"; do
        [[ ! -L $path && ( ! -e $path || -f $path ) ]] || die 'Unsafe SQLite sidecar file.'
    done
fi
log "Protected runtime configuration present. Components (1=enabled): Auth=$auth_enabled Sudo=$sudo_enabled."

cached=$(repo_git rev-parse --verify 'refs/remotes/origin/main^{commit}') || die 'Missing cached origin/main.'
remote=$cached
if (( local_only )); then
    log "Local-only check. Cached origin/main $cached. GitHub freshness is unknown."
else
    log 'Fetching main updates Git objects and FETCH_HEAD. origin/main advances only after ancestry validation.'
    repo_git fetch --quiet --no-tags --no-prune --no-prune-tags --no-auto-maintenance \
        --no-write-commit-graph --no-recurse-submodules --refmap= origin refs/heads/main \
        >/dev/null 2>&1 || die 'Git fetch failed. Check GitHub authentication and connectivity.'
    remote=$(repo_git rev-parse --verify 'FETCH_HEAD^{commit}') || die 'Fetched main is not a commit.'
    repo_git merge-base --is-ancestor "$cached" "$remote" ||
        die 'Remote main diverged or was rewound relative to cached origin/main.'
    repo_git merge-base --is-ancestor "$head" "$remote" ||
        die 'Current HEAD is ahead of or diverged from remote main.'
    if [[ $remote != "$cached" ]]; then
        repo_git update-ref refs/remotes/origin/main "$remote" "$cached" ||
            die 'origin/main changed during the check.'
    fi
    log "Fetched origin/main $remote."
fi

if [[ $mode == apply ]]; then
    target=$(repo_git rev-parse --disambiguate="$requested") || die 'Cannot resolve requested SHA.'
    [[ $target =~ ^[0-9a-f]{40}$ ]] || die 'Requested SHA is missing or ambiguous.'
    [[ $(repo_git cat-file -t "$target") == commit ]] || die 'Requested SHA is not a commit.'
    repo_git merge-base --is-ancestor "$target" "$remote" || die 'Target is outside trusted origin/main history.'
else
    target=$remote
fi
repo_git merge-base --is-ancestor "$head" "$target" || die 'Target is not a fast-forward from HEAD.'
log "Target $target."
if [[ $head == "$target" ]]; then
    log 'HEAD is already at the target.'
else
    log 'Incoming commit IDs (up to 20):'
    repo_git log --format='%h' -20 "$head..$target"
    repo_git diff --no-ext-diff --shortstat "$head" "$target"
fi

protected_target=$(repo_git ls-tree -r --name-only "$target" -- "${PROTECTED[@]}")
[[ -z $protected_target ]] || die 'Target tracks a protected runtime path.'
for directory in bot napcat; do
    [[ $(repo_git cat-file -t "$target:$directory") == tree ]] || die "Target replaces $directory."
done

# Check new paths, including ignored files and symlink ancestors, before any stop.
check_new_paths() {
    local path parent
    while IFS= read -r -d '' path; do
        if [[ -e $path || -L $path ]]; then
            printf 'Incoming path already exists: %q\n' "$path" >&2
            return 1
        fi
        parent=$path
        while [[ $parent == */* ]]; do
            parent=${parent%/*}
            if [[ -L $parent || ( -e $parent && ! -d $parent ) ]]; then
                printf 'Incoming path blocked by: %q\n' "$parent" >&2
                return 1
            fi
        done
    done
}
repo_git diff --no-renames --diff-filter=A --name-only -z "$head" "$target" |
    check_new_paths || die 'An incoming path conflicts with an existing local path.'

changed() {
    local result
    if repo_git diff --quiet "$head" "$target" -- "$@"; then return 1; else result=$?; fi
    (( result == 1 )) || die 'Unable to compare target changes.'
    return 0
}
db_version() {
    local version
    [[ -f $1 && -s $1 && ! -L $1 ]] || return 1
    version=$(sqlite3 -readonly -batch -bail "$1" 'PRAGMA user_version;' 2>/dev/null) || return 1
    [[ $version =~ ^[0-9]+$ ]] || return 1
    printf '%s\n' "$version"
}
target_schema_version() {
    # Read the target constant without running code from a commit under review.
    repo_git show "$target:bot/database.py" | "$PYTHON" -I -B -c '
import ast
import sys

versions = [node.value.value for node in ast.parse(sys.stdin.buffer.read()).body
            if isinstance(node, ast.Assign) and len(node.targets) == 1
            and isinstance(node.targets[0], ast.Name) and node.targets[0].id == "SCHEMA_VERSION"
            and isinstance(node.value, ast.Constant)]
if len(versions) != 1 or type(versions[0]) is not int or not 0 < versions[0] <= 2147483647:
    sys.exit(1)
print(versions[0])
' 2>/dev/null
}
deps=0 migration=0 units_changed=0 compose_changed=0 tool_changed=0 update_api=0 update_bot=0
if changed requirements.txt requirements.in; then deps=1; fi
if (( auth_enabled )); then
    schema=$(db_version "$DB") || die 'Unable to read database version.'
    target_schema=$(target_schema_version) || die 'Unable to determine target authorization schema version.'
    (( schema <= target_schema )) || die 'Authorization database is newer than the target schema.'
    if (( schema < target_schema )) || changed bot/database.py bot/migrate.py bot/migrations; then migration=1; fi
    log "Authorization schema: installed=$schema target=$target_schema."
fi
if changed deploy/systemd; then units_changed=1; fi
if changed deploy/update.sh deploy/service_auth_mode.py deploy/plugin_update.py; then tool_changed=1; fi
if changed napcat ':(exclude)napcat/.env.example'; then compose_changed=1; fi
if changed bot/mc_api.py; then update_api=1; fi
if changed bot/bot.py bot/binding_service.py bot/notify_client.py bot/plugins; then update_bot=1; fi
if (( deps || migration )) || changed bot ':(exclude)bot/.env.example' ':(exclude)bot/mc_api.py' \
    ':(exclude)bot/bot.py' ':(exclude)bot/binding_service.py' ':(exclude)bot/notify_client.py' \
    ':(exclude)bot/plugins'; then
    update_api=1 update_bot=1
fi
enabled_plugins=
declare -a plugin_updates=() plugin_args=()
plugin_config() {
    "$PYTHON" -I -B deploy/service_auth_mode.py "$BOT" --plugins 2>/dev/null
}
current_plugins=$(repo_git ls-tree "$head" -- plugins) || die 'Cannot inspect installed plugin tree.'
target_plugins=$(repo_git ls-tree "$target" -- plugins) || die 'Cannot inspect target plugin tree.'
if [[ -n $current_plugins || -n $target_plugins ]]; then
    enabled_plugins=$(plugin_config) || die 'Unable to validate EXTERNAL_PLUGINS for the Bot unit.'
    planned=$("$PYTHON" -I -B deploy/plugin_update.py plan "$head" "$target" <<< "$enabled_plugins") ||
        die 'Unable to validate managed plugin metadata or installed versions.'
    if [[ -n $planned ]]; then
        mapfile -t plugin_updates <<< "$planned"
        update_api=1 update_bot=1
    fi
fi
log "Managed plugin installations/upgrades: ${#plugin_updates[@]}."
log "Changes (1=yes): dependencies=$deps migration=$migration systemd=$units_changed napcat=$compose_changed updater=$tool_changed."
log "Planned service operations (1=yes): API=$update_api Bot=$update_bot."
log 'Review target commit and CI manually before Apply. Service changes require a maintenance window.'

active() { systemctl is-active --quiet "$1"; }
napcat_status() {
    timeout 5s docker inspect --format '{{.State.Status}} {{if .State.Health}}{{.State.Health.Status}}{{else}}none{{end}}' \
        mc-qq-napcat 2>/dev/null
}
for unit in "$API" "$BOT"; do
    if active "$unit"; then log "$unit active"; else log "$unit not active"; fi
done
napcat=$(napcat_status) || napcat=unavailable
case "$napcat" in
    'running healthy'|'running none') log "NapCat $napcat." ;;
    *) log 'NapCat is unavailable, stopped or not healthy.' ;;
esac
if (( units_changed || compose_changed || tool_changed )); then
    log 'Manual maintenance required for systemd, NapCat or updater changes.'
fi
[[ $mode == apply ]] || exit 0
(( ! units_changed && ! compose_changed && ! tool_changed )) ||
    die 'Apply does not install unit changes, modify NapCat or replace the running updater.'
[[ $head != "$target" ]] || (( migration || ${#plugin_updates[@]} )) ||
    die 'HEAD is already at the target. No upgrade ran. After a failed run, follow manual recovery.'

required_files=(bot/bot.py bot/mc_api.py requirements.txt)
if (( auth_enabled )); then required_files+=(bot/database.py bot/migrate.py); fi
for required in "${required_files[@]}"; do
    entry=$(repo_git ls-tree "$target" -- "$required") || die "Cannot inspect target file: $required"
    [[ $entry =~ ^100(644|755)[[:space:]]blob[[:space:]] ]] || die "Missing or non-regular target file: $required"
done
target_entries=$(repo_git ls-tree -r "$target" -- bot napcat) || die 'Cannot inspect target runtime trees.'
if [[ $target_entries =~ (^|$'\n')(120000|160000)\  ]]; then
    die 'Target runtime tree contains a symbolic link or submodule.'
fi

api_ready() {
    local expected_auth=${1:-$auth_enabled} expected_sudo=${2:-$sudo_enabled} pid
    active "$API" || return 1
    pid=$(systemctl show -p MainPID --value "$API") || return 1
    [[ $pid =~ ^[1-9][0-9]*$ ]] || return 1
    ss -H -ltnp 'sport = :18765' |
        awk -v pid="$pid" '$4 != "127.0.0.1:18765" || index($0,"pid=" pid ",")==0 {bad=1} END {exit !(NR==1 && !bad)}' ||
        return 1
    curl -q --noproxy '*' -s --max-time 3 -w '\n%{http_code}' http://127.0.0.1:18765/internal/health |
        "$PYTHON" -I -B -c '
import json
import sys
body, _, code = sys.stdin.read(8193).rpartition("\n")
try:
    payload = json.loads(body)
except ValueError:
    sys.exit(1)
auth, sudo = (value == "1" for value in sys.argv[1:])
sys.exit(not (code == "200" and isinstance(payload, dict)
              and payload.get("status") == "ok" and payload.get("auth_enabled") is auth
              and "sudo_connected" in payload
              and (isinstance(payload["sudo_connected"], bool) if sudo else payload["sudo_connected"] is None)))
' "$expected_auth" "$expected_sudo" 2>/dev/null || return 1
    if (( expected_auth )); then
        [[ $(curl -q --noproxy '*' -s --max-time 3 -o /dev/null -w '%{http_code}' \
            http://127.0.0.1:18765/internal/mc/snapshot) == 401 ]]
    fi
}
bot_ready() {
    local check_components=${1:-1} pid invocation
    active "$BOT" || return 1
    pid=$(systemctl show -p MainPID --value "$BOT") || return 1
    invocation=$(systemctl show -p InvocationID --value "$BOT") || return 1
    [[ $pid =~ ^[1-9][0-9]*$ && $invocation =~ ^[0-9a-f]{32}$ ]] || return 1
    ss -H -tnp |
        awk -v pid="$pid" '$1=="ESTAB" && $5=="127.0.0.1:13001" && index($0,"pid=" pid ",") {ok=1} END {exit !ok}' ||
        return 1
    timeout 4s journalctl --no-pager -q -o cat -u "$BOT" "_SYSTEMD_INVOCATION_ID=$invocation" 2>/dev/null |
        awk -v check="$check_components" -v expected="MC-QQ-Tools components: auth=$auth_enabled sudo=$sudo_enabled" '
            /^MC-QQ-Tools components: auth=[01] sudo=[01]$/ && !seen {components=$0; seen=1}
            /Bot [0-9]+ disconnected/ {ok=0}
            /Bot [0-9]+ connected/ {ok=1}
            END {exit !(ok && (!check || components == expected))}'
}
wait_ready() {
    local attempt
    for ((attempt=1; attempt<=15; attempt++)); do
        if "$1"; then return 0; fi
        sleep 2
    done
    return 1
}

db_checked_version() {
    local result
    result=$(sqlite3 -readonly -batch -bail "$1" 'PRAGMA quick_check;' 2>/dev/null) || return 1
    [[ $result == ok ]] || return 1
    db_version "$1"
}
backup_database() {
    local kind=$1 version saved_version
    if [[ ! -e $BACKUPS && ! -L $BACKUPS ]]; then
        install -d -m 0700 -- "$BACKUPS" || die 'Could not create backup directory.'
    fi
    [[ -d $BACKUPS && ! -L $BACKUPS && $(stat -c '%u:%a' -- "$BACKUPS") == 0:700 ]] ||
        die 'Backup directory must be a real root-owned directory with mode 700.'
    version=$(db_version "$DB") || die 'Unable to read database version.'
    incomplete_backup=$(mktemp "$BACKUPS/auth-$kind-$(date -u +%Y%m%dT%H%M%SZ).XXXXXXXX.db") ||
        die 'Could not reserve a unique backup file.'
    sqlite3 -readonly -batch -bail "$DB" ".backup '$incomplete_backup'" >/dev/null 2>&1 ||
        die 'SQLite backup failed.'
    [[ -s $incomplete_backup && $(stat -c '%u:%a' -- "$incomplete_backup") == 0:600 ]] ||
        die 'Backup is empty or does not have root ownership and mode 600.'
    saved_version=$(db_checked_version "$incomplete_backup") || die 'Backup quick_check or schema version failed.'
    [[ $saved_version == "$version" ]] || die 'Backup schema version differs from source.'
    verified_backup=$incomplete_backup
    incomplete_backup=
    log "Verified backup (schema $saved_version): $verified_backup"
}
pip_locked() {
    PIP_CONFIG_FILE=/dev/null "$PYTHON" -I -m pip --isolated --disable-pip-version-check --no-cache-dir "$@"
}

if (( update_api || update_bot )); then
    [[ $napcat == 'running healthy' || $napcat == 'running none' ]] || die 'NapCat baseline is not running.'
    # A healthy API can transition from Auth disabled after its database is migrated.
    if api_ready; then
        :
    elif (( auth_enabled )) && { api_ready 0 "$sudo_enabled" || api_ready 0 "$((1 - sudo_enabled))"; }; then
        update_api=1 update_bot=1
        log 'The API currently has authorization disabled. Both services will be restarted.'
    else
        die 'API or OneBot baseline health is unverified; review locally.'
    fi
    bot_ready 0 || die 'API or OneBot baseline health is unverified; review locally.'
    if (( ! update_bot )) && ! bot_ready; then
        update_bot=1
        log 'The running Bot did not report the expected components. Bot will be restarted and verified.'
    fi
fi
if (( deps || ${#plugin_updates[@]} )); then
    phase=wheel-download
    scratch=$(mktemp -d /tmp/mc-qq-tools-update.XXXXXXXX) || die 'Cannot create private download directory.'
    repo_git show "$target:requirements.txt" >"$scratch/requirements.txt" || die 'Cannot read target lock file.'
    # Accept only pinned package entries and the platform marker used by this project.
    awk 'BEGIN { quote=sprintf("%c",34); marker="; sys_platform == " quote "win32" quote "$" }
        /^[[:space:]]*(#|$)/ {next}
        {line=$0; sub(marker,"",line); if (line !~ /^[a-zA-Z0-9][a-zA-Z0-9._-]*(\[[a-zA-Z0-9._,-]+\])?==[0-9][a-zA-Z0-9.!+-]*$/) bad=1; n++}
        END {exit !(n && !bad)}' "$scratch/requirements.txt" || die 'Target lock contains unreviewed directives or unpinned packages.'
    mkdir "$scratch/wheels"
    if (( deps )); then
        pip_locked download --index-url https://pypi.org/simple --only-binary=:all: \
            --dest "$scratch/wheels" -r "$scratch/requirements.txt" >/dev/null 2>&1 ||
            die 'Dependency wheel download failed.'
    fi
    if (( ${#plugin_updates[@]} )); then
        PIP_CONFIG_FILE=/dev/null "$PYTHON" -I -B deploy/plugin_update.py prepare "$target" "$scratch" \
            "${plugin_updates[@]}" >/dev/null 2>&1 || die 'Plugin build or offline dependency preflight failed.'
        plugin_args=(-c "$scratch/constraints.txt" "$scratch"/built/*.whl)
    fi
    log 'Target dependency wheels downloaded before stopping services.'
fi

if (( auth_enabled && (update_api || update_bot) )); then
    phase=backup
    backup_database online
fi
phase=preflight
clean_worktree
[[ $(repo_git rev-parse HEAD) == "$head" && $(repo_git symbolic-ref --short HEAD) == main ]] ||
    die 'HEAD or branch changed during preflight.'
checked_modes=$(shared_component_modes) || exit 1
[[ $checked_modes == "$component_modes" ]] || die 'The service component modes changed during preflight.'
if [[ -n $enabled_plugins ]]; then
    checked_plugins=$(plugin_config) || die 'Unable to recheck EXTERNAL_PLUGINS.'
    [[ $checked_plugins == "$enabled_plugins" ]] || die 'EXTERNAL_PLUGINS changed during preflight.'
fi
phase=stop
if (( update_bot )); then
    systemctl stop "$BOT" >/dev/null 2>&1 || die 'Failed to stop Bot.'
    log "Stopped $BOT."
fi
if (( update_api )); then
    systemctl stop "$API" >/dev/null 2>&1 || die 'Failed to stop API.'
    log "Stopped $API."
fi
if (( migration )); then
    phase=offline-backup
    for unit in "$BOT" "$API"; do
        [[ $(systemctl show -p ActiveState --value "$unit") == inactive ]] || die "Unit is not stopped: $unit"
    done
    backup_database stopped
fi

phase=git-update
if [[ $head != "$target" ]]; then
    repo_git merge --ff-only --no-autostash --no-overwrite-ignore "$target" >/dev/null 2>&1 ||
        die 'Fast-forward failed. Inspect the repository locally.'
    log "Updated source to $target."
fi
[[ $(repo_git rev-parse HEAD) == "$target" ]] || die 'HEAD does not match requested target.'
if (( deps || ${#plugin_updates[@]} )); then
    phase=dependencies
    pip_locked install --no-index --find-links "$scratch/wheels" --only-binary=:all: \
        -r "$scratch/requirements.txt" "${plugin_args[@]}" >/dev/null 2>&1 && pip_locked check >/dev/null 2>&1 ||
        die 'Dependency installation or pip check failed.'
    log 'Locked dependencies installed and checked.'
fi
if (( migration )); then
    phase=migration
    for unit in "$BOT" "$API"; do
        [[ $(systemctl show -p ActiveState --value "$unit") == inactive ]] || die "Unit is not stopped: $unit"
    done
    "$PYTHON" -B bot/migrate.py >/dev/null 2>&1 || die 'Project SQLite migration failed.'
    version=$(db_checked_version "$DB") || die 'Post-migration quick_check or schema version failed.'
    [[ $version == "$target_schema" ]] || die 'Post-migration schema does not match the target version.'
    log "Project migration finished. Verified SQLite schema $version."
fi

if (( update_api || update_bot )); then
    phase=restart
    if (( update_api )); then
        attempted_starts+=("$API")
        systemctl start "$API" >/dev/null 2>&1 || die 'Failed to start API.'
        log "Started $API."
    fi
    phase=health
    wait_ready api_ready || die 'API PID, loopback listener or component health did not verify.'
    if (( auth_enabled )); then
        log 'API health verified on loopback, including snapshot HTTP 401 without credentials.'
    else
        log 'API health verified on loopback with authorization disabled.'
    fi
    if (( update_bot )); then
        phase=restart
        attempted_starts+=("$BOT")
        systemctl start "$BOT" >/dev/null 2>&1 || die 'Failed to start Bot.'
        log "Started $BOT."
    fi
    phase=health
    wait_ready bot_ready || die 'Bot OneBot connection or loaded components did not verify. Check journald locally.'
    api_ready || die 'API health changed after checking Bot.'
    napcat=$(napcat_status) || die 'NapCat status became unavailable.'
    [[ $napcat == 'running healthy' || $napcat == 'running none' ]] || die 'NapCat is not running or healthy.'
    log 'OneBot connection and both services verified.'
else
    log 'Source-only update. No service, dependency or database operations were needed.'
fi
log "Upgrade finished at $target."
