#!/bin/bash
# Generate per-surface agent definitions from the single-source role files in
# agents/roles/<name>.md. One role = one file; each surface's native format is
# derived from the canonical frontmatter plus an optional per-surface block.
#
#   gen_agents.sh <claude|codex|opencode|github> <out_dir>
#
# Role frontmatter (flat `key: value` lines, plus indented per-surface blocks):
#   name, description          required
#   effort                     reasoning effort: Claude `effort`, Codex
#                              `model_reasoning_effort` (low|medium|high|xhigh).
#                              `tier` is the pre-0.4.0 name and still works.
#                              Default: high.
#   maxTurns                   turn cap: Claude `maxTurns`, OpenCode `steps`.
#                              Default: 150.
#   surfaces                   [claude, codex, opencode, github] — where it's emitted
#   skills                     [a, b] — preloaded (Claude) / listed as Required Skills
#   claude: / codex: / opencode: / github:
#                              indented native keys passed through to that surface
#                              only (e.g. Claude hooks, Copilot handoffs). A key set
#                              here overrides the derived one (tools, effort, steps, …).
#                              For codex, `key: value` lines become `key = value`.
#
# Roles carry no tool, sandbox or permission restrictions. Claude and Copilot
# agents get every tool, Codex agents inherit the parent session's sandbox and
# OpenCode agents allow every action. A role is a persona, not a sandbox. The
# pre-0.6.0 `access` key is ignored. A native key in a surface block (tools,
# sandbox_mode, permissions) still restricts that one role.
#
# Explicit surface models take precedence. Legacy projects without a model
# profile keep parent inheritance and their original role inventory.
# Writes into <out_dir>; the caller does the merge-safe copy into the target.

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
AGENTS_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
ROLES_DIR="$AGENTS_DIR/roles"

[[ -f "$AGENTS_DIR/agentsync.conf" ]] && source "$AGENTS_DIR/agentsync.conf"
CODEX_EXEC_PREFIX="${CODEX_EXEC_PREFIX:-}"

MODEL_PROFILE="${MODEL_PROFILE:-inherit}"
case "$MODEL_PROFILE" in
    inherit) ;;
    subscriptions)
        : "${CLAUDE_FAST:=sonnet}" "${CLAUDE_STANDARD:=opus}" "${CLAUDE_STRONG:=fable}"
        : "${CODEX_STANDARD:=gpt-6.2-sol}" "${CODEX_STRONG:=gpt-6.3-astra}" ;;
    *) echo "Unknown MODEL_PROFILE: $MODEL_PROFILE" >&2; exit 1 ;;
esac

DEFAULT_EFFORT="high"
DEFAULT_MAX_TURNS=150

surface="${1:?usage: gen_agents.sh <surface> <out_dir>}"
out="${2:?usage: gen_agents.sh <surface> <out_dir>}"
mkdir -p "$out"

# Top-level scalar from the frontmatter (unindented `key: value`).
fm_get() {
    awk -v key="$2" '
        NR == 1 && $0 == "---" { in_fm = 1; next }
        in_fm && $0 == "---" { exit }
        in_fm && index($0, key ":") == 1 {
            v = substr($0, length(key) + 2); sub(/^[ \t]+/, "", v); sub(/[ \t]+$/, "", v)
            print v; exit
        }
    ' "$1"
}

# Per-surface block: lines indented under `<surface>:`, dedented by two spaces.
fm_block() {
    awk -v key="$2" '
        NR == 1 && $0 == "---" { in_fm = 1; next }
        in_fm && $0 == "---" { exit }
        in_fm && inb && /^  / { print substr($0, 3); next }
        in_fm && inb && /^[^ ]/ { inb = 0 }
        in_fm && $0 == key ":" { inb = 1 }
    ' "$1"
}

# Everything after the closing frontmatter fence, leading blank lines trimmed.
body() {
    awk '
        NR == 1 && $0 == "---" { in_fm = 1; next }
        in_fm && $0 == "---" { in_fm = 0; started = 0; next }
        in_fm { next }
        !started && /^[ \t]*$/ { next }
        { started = 1; print }
    ' "$1"
}

# "[a, b]" → one item per line.
list_items() {
    printf '%s\n' "$1" | tr -d '[]' | tr ',' '\n' | sed -e 's/^[[:space:]]*//' -e 's/[[:space:]]*$//' -e '/^$/d'
}

# Does the block define a top-level key?
block_has() { printf '%s\n' "$1" | grep -q "^$2:"; }

# Block minus the given top-level keys (and their indented children).
block_without() {
    local blk="$1"; shift
    printf '%s\n' "$blk" | awk -v drop="$*" '
        BEGIN { n = split(drop, d, " "); for (i = 1; i <= n; i++) skip[d[i]] = 1 }
        /^[^ ]/ { k = $0; sub(/:.*/, "", k); cur = (k in skip) }
        !cur && NF { print }
    '
}

yaml_list() { # name, items...
    local name="$1"; shift
    [[ $# -gt 0 ]] || return 0
    echo "$name:"
    local i; for i in "$@"; do echo "  - $i"; done
}

skills_section() {
    [[ -n "$1" ]] || return 0
    echo "## Required Skills"
    echo ""
    echo "Load these skills before starting and apply them to every file you touch:"
    list_items "$1" | sed 's/^/- /'
    echo ""
}

toml_escape() { printf '%s' "$1" | sed -e 's/\\/\\\\/g' -e 's/"/\\"/g'; }

emit_claude() {
    local f="$1" name="$2" desc="$3" effort="$4" skills="$5" turns="$6" blk
    blk="$(fm_block "$f" claude)"
    echo "---"
    echo "name: $name"
    echo "description: $desc"
    if [[ -n "$model" ]]; then echo "model: $model"; fi
    block_has "$blk" effort || echo "effort: $effort"
    block_has "$blk" maxTurns || echo "maxTurns: $turns"
    if [[ -n "$skills" ]] && ! block_has "$blk" skills; then
        # shellcheck disable=SC2046
        yaml_list skills $(list_items "$skills")
    fi
    # Inline lists in the block ([a, b]) are expanded to YAML lists for Claude.
    printf '%s\n' "$blk" | awk '
        /^[^ ][^:]*: \[.*\]$/ {
            k = $0; sub(/:.*/, "", k); v = $0; sub(/^[^:]*: \[/, "", v); sub(/\]$/, "", v)
            print k ":"; n = split(v, a, ","); for (i = 1; i <= n; i++) { gsub(/^ +| +$/, "", a[i]); if (a[i] != "") print "  - " a[i] }
            next
        }
        NF { print }
    '
    echo "---"
    echo ""
    body "$f"
}

emit_codex() {
    local f="$1" name="$2" desc="$3" effort="$4" skills="$5" turns="$6" blk b
    blk="$(fm_block "$f" codex)"
    b="$(skills_section "$skills")"
    if [[ -n "$CODEX_EXEC_PREFIX" ]]; then
        b="$b

## Command Environment

Codex shells don't load the project's environment on their own. Run every project command through it: \`$CODEX_EXEC_PREFIX <command>\` (from inside the owning repo). If a tool reports \"command not found\", retry through the prefix before concluding it's missing.
"
    fi
    b="$b

$(body "$f")"
    b="$(printf '%s\n' "$b" | awk 'NF { started = 1 } started')"
    if [[ -n "$CODEX_EXEC_PREFIX" ]]; then
        # `cd <dir> && cmd` → `cd <dir> && <prefix> cmd` (idempotent).
        local p; p="$(printf '%s' "$CODEX_EXEC_PREFIX" | sed 's/[&/\]/\\&/g')"
        b="$(printf '%s\n' "$b" | sed -E "s/(cd [^ &;\`]+ && )/\1$p /g; s/($p )+/$p /g")"
    fi
    if printf '%s' "$b" | grep -q '"""'; then
        echo "gen_agents: $f body contains a TOML triple-quote (\"\"\")" >&2; exit 1
    fi
    echo "name = \"$(toml_escape "$name")\""
    echo "description = \"$(toml_escape "$desc")\""
    if [[ -n "$model" ]]; then printf 'model = "%s"\n' "$model"; fi
    block_has "$blk" model_reasoning_effort || echo "model_reasoning_effort = \"$effort\""
    printf '%s\n' "$blk" | awk '
        /^[^ ][^:]*:/ {
            k = $0; sub(/:.*/, "", k); v = $0; sub(/^[^:]*:[ \t]*/, "", v)
            if (v !~ /^(\[|"|[0-9.]+$|true$|false$)/) { gsub(/"/, "\\\"", v); v = "\"" v "\"" }
            print k " = " v
        }
    '
    echo ""
    echo 'developer_instructions = """'
    printf '%s\n' "$b" | sed 's/\\/\\\\/g'
    echo '"""'
}

emit_opencode() {
    local f="$1" name="$2" desc="$3" effort="$4" skills="$5" turns="$6" blk
    blk="$(fm_block "$f" opencode)"
    echo "---"
    echo "description: $desc"
    if [[ -n "$model" ]]; then echo "model: $model"; fi
    block_has "$blk" mode || echo "mode: subagent"
    block_has "$blk" steps || echo "steps: $turns"
    # `permission` is the older spelling; never emit both.
    if ! block_has "$blk" permissions && ! block_has "$blk" permission; then
        echo "permissions:"
        echo '  - action: "*"'
        echo '    resource: "*"'
        echo '    effect: allow'
    fi
    printf '%s\n' "$blk" | awk 'NF'
    echo "---"
    echo ""
    skills_section "$skills"
    body "$f"
}

emit_github() {
    local f="$1" name="$2" desc="$3" effort="$4" skills="$5" turns="$6" blk
    blk="$(fm_block "$f" github)"
    echo "---"
    echo "name: $name"
    echo "description: $desc"
    printf '%s\n' "$blk" | awk 'NF'
    echo "---"
    echo ""
    skills_section "$skills"
    body "$f"
}

case "$surface" in
    claude|opencode) ext=".md" ;;
    codex)           ext=".toml" ;;
    github)          ext=".agent.md" ;;
    *) echo "gen_agents: unknown surface '$surface'" >&2; exit 1 ;;
esac

# The emitters read the dynamically scoped model. All variants reuse the
# original role body, skill list and surface options.
render() {
    local role="$1" model="${2:-}" description="$desc"
    if [[ ! "$role" =~ ^[a-zA-Z0-9_-]+$ || -e "$out/$role$ext" ]]; then
        echo "Invalid or duplicate generated role: $role" >&2
        exit 1
    fi
    if [[ -n "$model" && ! "$model" =~ ^[a-zA-Z0-9._/-]+$ ]]; then
        echo "Invalid model identifier for $role" >&2
        exit 1
    fi
    if [[ "$role" != "$name" ]]; then description="$desc Use $model."; fi
    "emit_$surface" "$f" "$role" "$description" "$effort" "$skills" "$turns" > "$out/$role$ext"
    n=$((n + 1))
}

[[ -d "$ROLES_DIR" ]] || exit 0
n=0
for f in "$ROLES_DIR"/*.md; do
    [[ -f "$f" ]] || continue
    name="$(fm_get "$f" name)"
    desc="$(fm_get "$f" description)"
    if [[ -z "$name" || -z "$desc" ]]; then
        echo "gen_agents: $f needs name and description" >&2; exit 1
    fi
    surfaces="$(fm_get "$f" surfaces)"
    if [[ -n "$surfaces" ]] && ! list_items "$surfaces" | grep -qx "$surface"; then
        continue
    fi
    effort="$(fm_get "$f" effort)"; [[ -n "$effort" ]] || effort="$(fm_get "$f" tier)"
    effort="${effort:-$DEFAULT_EFFORT}"
    turns="$(fm_get "$f" maxTurns)"
    turns="${turns:-$DEFAULT_MAX_TURNS}"
    skills="$(fm_get "$f" skills)"
    [[ "$(list_items "$skills" | wc -l | tr -d ' ')" == "0" ]] && skills=""
    if [[ "$MODEL_PROFILE" == inherit ]] || block_has "$(fm_block "$f" "$surface")" model; then
        render "$name"
        continue
    fi
    case "$surface:$name" in
        claude:architect|claude:code-reviewer) render "$name" "$CLAUDE_STRONG" ;;
        claude:engineer)
            render "$name" "$CLAUDE_STANDARD"
            render engineer-mechanical "$CLAUDE_FAST"
            render engineer-complex "$CLAUDE_STRONG" ;;
        claude:librarian) render "$name" "$CLAUDE_FAST" ;;
        codex:architect|codex:code-reviewer) render "$name" "$CODEX_STRONG" ;;
        codex:engineer)
            render "$name" "$CODEX_STANDARD"
            render engineer-complex "$CODEX_STRONG" ;;
        codex:librarian) render "$name" "$CODEX_STANDARD" ;;
        opencode:architect|opencode:code-reviewer)
            render "$name" "claude-agent/$CLAUDE_STRONG"
            render "$name-fable" "claude-agent/$CLAUDE_STRONG"
            render "$name-astra" "openai/$CODEX_STRONG" ;;
        opencode:engineer)
            render "$name" "claude-agent/$CLAUDE_STANDARD"
            render engineer-mechanical "claude-agent/$CLAUDE_FAST"
            render engineer-complex "claude-agent/$CLAUDE_STRONG"
            render engineer-astra "openai/$CODEX_STRONG" ;;
        opencode:librarian) render "$name" "claude-agent/$CLAUDE_FAST" ;;
        *) render "$name" ;;
    esac
done
echo "  generated $n $surface agent(s) from roles/"
