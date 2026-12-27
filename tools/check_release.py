"""Check an unpacked public source tree offline, before installing or building."""
from __future__ import annotations

import argparse
import hashlib
import os
import re
import stat
import sys
from pathlib import Path

MIB = 1024 * 1024
MAX_FILE = 5 * MIB
MAX_TREE = 128 * MIB
MAX_FILES = 30000
PRIVATE_DIRS = set("""
.ssh .aws .azure .config .gnupg .codex .claude .cursor .agents .dsh .supermarketing
.scratch .worktrees .idea .vscode .cache .local .playwright .playwright-mcp
__pycache__ .pytest_cache .mypy_cache .ruff_cache .tox .venv venv node_modules
.pnpm-store .turbo .next .vite .parcel-cache dist out build target coverage
htmlcov test-results playwright-report .nyc_output outputs logs private
browser-data browser_data user-data user_data userdatadir user-data-dir
chrome-profile browser-profile cookies cache indexeddb default
.runtime .data .state .worktree .history .devcontainer .windsurf .kilo .continue
artifacts ledgers screenshots downloads tmp temp .tmp .output .build .logs
personal-skills personal_skills private-skills private_skills
""".split()) | {"local storage", "user data", "session storage"}
PRIVATE_FILES = set("""
.ds_store .netrc .pypirc .npmrc .git-credentials .coverage id_rsa id_dsa
id_ecdsa id_ed25519 cookies cookies.txt cookies.json cookie.json auth.json
credentials credentials.json secrets.json secrets.yaml secrets.yml tokens.json
storage-state.json storagestate.json storage_state.json accounts.json
operations.json ledger.json sessions.json history .envrc .env
accounts.csv leads.csv orders.csv customers.csv accounts.yaml operations.yaml
auth_state.json browser_state.json browser-state.json auth-state.json
""".split()) | {"login data", "local state", "web data", "network persistent state"}
PRIVATE_EXT = re.compile(
    r"\.(?:db|sqlite3?|db3|sqlitedb)(?:[-.].*)?$|\.log(?:\..*)?$|"
    r"\.(?:jsonl|ndjson|har|pem|key|p12|pfx|jks|kdbx|pyc|pyo|tsbuildinfo|code-workspace|bak|swp)$"
)
MEDIA = re.compile(
    r"\.(?:png|jpe?g|gif|bmp|tiff?|webp|avif|heic|svgz?|icns|ico|mp[34]|mov|mkv|webm|"
    r"wav|aac|ogg|flac|m4a|pdf|docx?|xlsx?|pptx?|zip|tar|gz|tgz|bz2|xz|7z|rar|"
    r"woff2?|ttf|otf|safetensors|gguf|onnx|pt|bin|wasm|exe|dll|so|dylib)$"
)
FRONTEND = "apps/marketing/web/frontend/"
SOURCE_IMAGES = {FRONTEND + "src/assets/mark.svg"} | {FRONTEND + "public/" + f for f in ("icons.svg", "favicon.svg")} | {
    FRONTEND + "src/assets/platform/" + f + ".svg"
    for f in ("bilibili", "xiaohongshu", "wechat", "kuaishou", "zhihu")
}

# Upstream assets and reviewed screenshots of fictional accounts.
BINARY_ASSETS = {
    "docs/assets/workflow.png":
        "02e52dadc4cf2a14f9259a50d5d97e879f549ab8764bffe94927c8af3ab841f7",
    "docs/assets/studio.png":
        "08d587b1b650da25e6b4a892408a68ef3d713c7f2871e7729f1ff5bbae2f983f",
    "docs/assets/workspace.png":
        "2e97a5344e1a455e8375311e4a6378656a34d1363564954d043ccf7f43cd9f2b",
    "docs/assets/work-mobile.png":
        "342d5bcaf82980606a28d6de85d3fdc70ae0347c44b5410828452a0a1f32a766",
    "apps/web/public/apple-touch-icon.png":
        "30a68c6871fc3974968cd285c63c42ddc80aa0e4d37a349cb4dbe824fa52ab92",
    "apps/web/public/icon-192.png":
        "dfbf42e79fa2a44fedb67497efa81e897e446f64b313531738f32974a117602c",
    "apps/web/public/icon-512.png":
        "0aa6ff8cac04541957b937465341e1840e0323d6076f0c7f3c61ff937b7e6d63",
    "apps/web/public/icon-maskable-512.png":
        "0b80994078a417bf33370e6c4e5b6174313bbece29ce7f3e8c6dc538d6ec46eb",
    "packages/client/ui-brand-official/src/client/assets/breach-atlas.webp":
        "6ab7c778b7085b0248525bd5640933eee2891c836ba33129a1bd6bbae80eaf63",
    "packages/client/ui-chat/src/client/assets/running-whale@2x.png":
        "0fd990d118113d19af7af4480f2b55d610b103451a08be6f7bf5a146823f8bd3",
    "packages/client/ui-settings-account/src/client/assets/onboarding-recharge-dark.webp":
        "4f15ead19e6dd0ab11e0c18e714100d93165e918bc5dff295768df990b867906",
    "packages/client/ui-settings-account/src/client/assets/onboarding-recharge-zh-dark.webp":
        "d478f72fd6164dfdf1b5b6075de13da8d9a4c25c1ebe93a6551cf9f3dedb6e3e",
    "packages/client/ui-settings-account/src/client/assets/onboarding-recharge-zh.webp":
        "a0b69c96f77d2fa17ce389138ff8f81440a763276797ded26a00f25b9225a46f",
    "packages/client/ui-settings-account/src/client/assets/onboarding-recharge.webp":
        "daf860072838c7a523fe9fa26d38410704dc77b256710044a8911f43233f73b0",
    "packages/client/ui-settings-account/src/client/assets/onboarding-welcome-dark.webp":
        "de8464ad8be38ad86fcf216d349feae85631595d51771adec6925e2372316f5c",
    "packages/client/ui-settings-account/src/client/assets/onboarding-welcome-zh-dark.webp":
        "1e255fc10c7266954b462aef7dc40d9bc46c77aba1cb66dfd104426ef89e7504",
    "packages/client/ui-settings-account/src/client/assets/onboarding-welcome-zh.webp":
        "1c9c7a7f6c05c24130d68659bd6d94e244a8463f71acc19c3343ab77e25ca56b",
    "packages/client/ui-settings-account/src/client/assets/onboarding-welcome.webp":
        "dab00cd6076c7b59461977d95a41fcb3fe4862351bf628bbd362364d32dd048c",
    "packages/client/ui-theme/src/styles/montserrat-light.woff2":
        "da25f1327eb1dcc70c193897b5d7e00d31821d9518c0a49e073ff50d97a3f10a",
    "packages/client/ui-theme/src/styles/montserrat-medium.woff2":
        "8a81ca6f05cb6831d5487e4b287ce5a625a718c39226b736f155900adc394166",
    "packages/client/ui-theme/src/styles/montserrat-regular.woff2":
        "0f4a15e29a9535af580a64db967929a8d6b202fad9a467be390619a591d2c4c5",
    "packages/experimental/cua-macos/native/DSHComputerUse.icns":
        "b4b2f3d5f945a7547bc2538e869d459fde37e400330b01dbe30fca5a7bf4cfe4",
    "packages/experimental/skill-badge/assets/dsh-badge.png":
        "f2c4f5ec9cbe847c0c763545c4d839efa8485bc74203733d0a0e8259f233c653",
}
SOURCE_IMAGES.update({
    "apps/web/public/favicon-dark.svg",
    "apps/web/public/favicon.svg",
    "packages/client/ui-settings-account/src/client/assets/onboarding-back.svg",
    "packages/client/ui-settings-account/src/client/assets/onboarding-code.svg",
    "packages/client/ui-settings-account/src/client/assets/onboarding-compact.svg",
    "packages/client/ui-settings-account/src/client/assets/onboarding-detailed.svg",
    "packages/client/ui-settings-account/src/client/assets/onboarding-office.svg",
    "packages/client/ui-settings-account/src/client/assets/onboarding-standard.svg",
    "packages/experimental/auto-review/docs/preview.svg",
    "packages/experimental/auto-review/docs/preview.zh.svg",
    "packages/experimental/auto-review/icon.svg",
    "packages/experimental/badge-skill-bundle/docs/preview.svg",
    "packages/experimental/badge-skill-bundle/docs/preview.zh.svg",
    "packages/experimental/badge-skill-bundle/icon.svg",
    "packages/experimental/cot-translation-bundle/docs/preview.svg",
    "packages/experimental/cot-translation-bundle/docs/preview.zh.svg",
    "packages/experimental/cot-translation-bundle/icon.svg",
    "packages/experimental/creation-recommendations/icon.svg",
    "packages/experimental/cua-bundle/docs/preview.svg",
    "packages/experimental/cua-bundle/docs/preview.zh.svg",
    "packages/experimental/cua-bundle/icon.svg",
    "packages/experimental/cua-mcp/icon.svg",
    "packages/experimental/deepseek-chat-import/icon.svg",
    "packages/experimental/forge-bundle/docs/preview.svg",
    "packages/experimental/forge-bundle/docs/preview.zh.svg",
    "packages/experimental/forge-bundle/icon.svg",
    "packages/experimental/inspector/icon.svg",
    "packages/experimental/inspector-profile/docs/preview.svg",
    "packages/experimental/inspector-profile/docs/preview.zh.svg",
    "packages/experimental/inspector-profile/icon.svg",
    "packages/experimental/liveshare/icon.svg",
    "packages/experimental/personalized-recommendations/docs/preview.svg",
    "packages/experimental/personalized-recommendations/docs/preview.zh.svg",
    "packages/experimental/personalized-recommendations/icon.svg",
    "packages/experimental/plugin-market-bundle/docs/preview.svg",
    "packages/experimental/plugin-market-bundle/docs/preview.zh.svg",
    "packages/experimental/plugin-market-bundle/icon.svg",
    "packages/experimental/plugin-recommendations/icon.svg",
    "packages/experimental/ralph-bundle/docs/preview.svg",
    "packages/experimental/ralph-bundle/docs/preview.zh.svg",
    "packages/experimental/ralph-bundle/icon.svg",
    "packages/experimental/session-search/docs/preview.svg",
    "packages/experimental/session-search/docs/preview.zh.svg",
    "packages/experimental/session-search/icon.svg",
    "packages/experimental/session-titles-bundle/docs/preview.svg",
    "packages/experimental/session-titles-bundle/docs/preview.zh.svg",
    "packages/experimental/session-titles-bundle/icon.svg",
    "packages/experimental/skill-badge/icon.svg",
    "packages/experimental/subagent-oar/icon.svg",
    "packages/experimental/terminal-bundle/docs/preview.svg",
    "packages/experimental/terminal-bundle/docs/preview.zh.svg",
    "packages/experimental/terminal-bundle/icon.svg",
    "packages/experimental/timeline/docs/preview.svg",
    "packages/experimental/timeline/docs/preview.zh.svg",
    "packages/experimental/timeline/icon.svg",
    "packages/experimental/tool-worktree/docs/preview.svg",
    "packages/experimental/tool-worktree/docs/preview.zh.svg",
    "packages/experimental/tool-worktree/icon.svg",
    "packages/experimental/voice-input-bundle/docs/preview.svg",
    "packages/experimental/voice-input-bundle/docs/preview.zh.svg",
    "packages/experimental/voice-input-bundle/icon.svg",
    "packages/preset/agent-preset/skills/dsh-doc/templates/decoration/docs/preview.svg",
    "packages/preset/agent-preset/skills/dsh-doc/templates/decoration/icon.svg",
    "packages/preset/agent-preset/skills/dsh-doc/templates/mcp/docs/preview.svg",
    "packages/preset/agent-preset/skills/dsh-doc/templates/mcp/icon.svg",
    "packages/subagent/subagent-claude-code/icon.svg",
    "packages/subagent/subagent-codex/icon.svg",
})

# Exact source versions with URL suffixes, sample paths, an icon marker, inline
# SVGs and a synthetic snapshot key. All other rules still apply.
UPSTREAM_EXAMPLES = {
    "apps/marketing/skills/shared/scripts/platform_readback.py":
        ("home-path", "a827a2bc78fed038a95f5a6f5effe1415ef220ceb2eeeb1bb67daaa8f788ec02"),
    "apps/marketing/skills/shared/scripts/web_publisher.py":
        ("home-path", "7ee5f98ae4f7ee928058697fdbca7daee2a670903ce6a559ed47816c60838eb5"),
    "packages/test-support/client-runtime/src/remote.ts":
        ("home-path", "3c45d170dd07d64e753ee2743ed90021d05b57794b02aa20a3d1975f2fa3db19"),
    "packages/test-support/remote-mock/src/remote-mock.ts":
        ("home-path", "dfa0119fdf3d0aa6102c0781bc0a9b75c9082bc7ee9597941c5c94fc4a3cc0df"),
    "packages/experimental/badge-skill-bundle/docs/preview.svg":
        ("embedded-media", "e9d85b848936cb813d262d9d9ab13fcf2e66783b9fb74944d495408f38d41a23"),
    "packages/experimental/badge-skill-bundle/docs/preview.zh.svg":
        ("embedded-media", "1a3cceed4c77632e5b0291a9a4dc14fbbfcc8efc36f201b6f56b2641045fd2a0"),
    "packages/client/ui-plugin-manager/src/client/locales.ts":
        ("home-path", "92fb58326cc32e249e7925352d45008fd7d9e3536ed1a03fdabf6152cc8f2c63"),
    "packages/client/ui-primitives/src/code-file-icon-artwork.ts":
        ("credential", "1d4c6e8d77f46213258f6bf91acbaa4606cbbe09dff9b3fdc7404a90d5208515"),
    "packages/client/ui-settings-account/src/client/PlatformOverlay.module.css":
        ("embedded-media", "cc8866cd98033e652c075905914c4ef05810cf144c617cb43a6c4b326a263e31"),
    "packages/test-support/session-snapshot/src/harness.ts":
        ("credential", "ed68f5c53e792bafc8b424ed0241c81af0d747924ed211f24180d803335cee7f"),
    "packages/util/official-bundles/src/catalog.generated.ts":
        ("embedded-media", "dff4aed1c7b1819395b45a2bc3ab86e8b6b398c49a8955f0771c83230e235fd4"),
}


# Match complete literals. Environment references and empty template values are safe.
RULES = {
    "private-key": rb"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-----",
    "provider-token": rb"\b(?:sk-[\w-]{20,}|AKIA[A-Z0-9]{16}|gh[pousr]_[\w]{24,}|github_pat_[\w]{30,}|AIza[\w-]{30,}|xox[baprs]-[\w-]{20,})",
    "embedded-auth": rb"(?i)\b(?:https?|socks5h?|postgres(?:ql)?|redis|mysql)://[^\s/@:$]+:[^\s/@$]+@",
    "credential": rb"""(?ix)
        (?:(?:^|[\s"'`{,])(?=[\w.-]+["']?\s*[:=]\s*["'`])|^\s*(?:export\s+)?)
        (?:[\w.-]*[_-])?
        (?:api[_-]?key|access[_-]?key(?:[_-]?id)?|secret[_-]?key|client[_-]?secret|
        (?:access|refresh|auth|api|bot)[_-]?token|password|secret|token|_authToken)
        ["']?\s*[:=]\s*(?:["'`]|(?=[a-z0-9_./+-]+\s*$))
        (?!example|placeholder|dummy|your[-_]|replace[-_]|test[-_]|mock[-_]|x+["'])
        (?!/cgi-bin/|[a-z]+_base_url["']|[a-z]+_base_key["']|process\.env\.|_+[a-z_]+$|\+\+)
        [a-z0-9_.+/=-]{12,}(?=["'`\s]|$)""",
    "bearer": rb"(?i)\bbearer\s+[\w.+/=-]{20,}",
    "cookie-value": rb"""(?i)\b(?:set-)?cookie["']?\s*[:=]\s*["']?[\w.-]+=[\w%+./=-]{8,}""",
    "home-path": rb"""(?i)(?:^|[\s"'=:(`]|file://)(?:/(?:Users|home)/|[A-Z]:[\\/]+Users[\\/]+)[\w.\x80-\xff-]+(?:[\\/]|(?=[\s"'`])|$)""",
    "local-proxy": rb"""(?i)\b(?:(?:https?|all|socks?)_proxy|proxy(?:_url|-server)?)["']?\s*[:=]\s*["']?(?:[a-z0-9]+://)?(?:127\.\d+\.\d+\.\d+|localhost|\[::1\]|0\.0\.0\.0):\d+""",
    "embedded-media": rb"(?i)data:(?:image|audio|video)/[\w.+-]+;base64,[a-z0-9+/]{256}",
}
PATTERNS = [(kind, re.compile(pattern, re.M)) for kind, pattern in RULES.items()]


def blocked(path: str, directory: bool) -> str | None:
    lower = path.casefold()
    name = lower.split("/")[-1]
    if name == ".git":
        return "nested-git"
    if lower.startswith("apps/marketing/profiles/") and lower.split("/")[3] != "_template":
        return "account-profile"
    editorial = "apps/marketing/skills/editorial/profiles"
    if lower.startswith(editorial + "/") and lower not in {
        editorial + "/brief.json", editorial + "/article.json"
    }:
        return "account-profile"
    if directory:
        if lower in {"apps/marketing/profiles", editorial}:
            return None
        if lower in {"workspace", "workspaces", "skills", "data", "sessions", "runtime", "operations"}:
            return "development-or-data-directory"
        if lower.startswith("apps/marketing/") and name in {"runtime", "operations", "data", "sessions"}:
            return "development-or-data-directory"
        if name in PRIVATE_DIRS or re.fullmatch(r"profile(?:s| \d+)?", name):
            return "private-or-generated-directory"
        return None
    if name.startswith(".env") and name not in {".env.example", ".env.sample", ".env.template"}:
        return "environment"
    if name in PRIVATE_FILES or PRIVATE_EXT.search(name) or re.search(
        r"(?:^|[-_.])(?:credentials?|ledger|cookies?|secrets?|private[-_]key|service[-_]account)"
        r"(?:[-_.].*)?\.(?:json|csv|ya?ml|toml|txt|ini)$", name
    ):
        return "private-or-generated-file"
    if MEDIA.search(name) and path not in SOURCE_IMAGES and path not in BINARY_ASSETS:
        return "unapproved-asset"
    return None


def scan(root: Path, terms: tuple[bytes, ...] = ()) -> int:
    issues = count = size = 0

    def report(path: str, line: int, kind: str) -> None:
        nonlocal issues
        issues += 1
        # Never include matching text, resolved targets, exceptions or private names.
        raw = os.fsencode(path)
        if any(term in raw for term in terms) or any(p.search(raw) for _, p in PATTERNS):
            path = "<redacted>"
        print(f"{ascii(path)[1:-1]}:{line}:{kind}")

    def visit(folder: Path) -> None:
        nonlocal count, size
        for item in sorted(folder.iterdir()):
            rel = item.relative_to(root).as_posix()
            if rel == ".git":
                if item.is_symlink() or getattr(item, "is_junction", lambda: False)():
                    report(rel, 0, "link")
                continue
            count += 1
            if count > MAX_FILES:
                raise OverflowError("entry-count")
            try:
                meta = item.lstat()
                if stat.S_ISLNK(meta.st_mode) or getattr(item, "is_junction", lambda: False)():
                    report(rel, 0, "link")
                    continue
                directory = stat.S_ISDIR(meta.st_mode)
                if any(term in os.fsencode(rel) for term in terms):
                    report(rel, 0, "private-name")
                    continue
                reason = blocked(rel, directory)
                if reason:
                    report(rel, 0, reason)
                    continue
                if directory:
                    visit(item)
                    continue
                if not stat.S_ISREG(meta.st_mode):
                    report(rel, 0, "special-file")
                    continue
                size += meta.st_size
                if size > MAX_TREE:
                    raise OverflowError("tree-size")
                if meta.st_size > MAX_FILE:
                    report(rel, 0, "file-size")
                    continue
                with item.open("rb") as stream:
                    data = stream.read(MAX_FILE + 1)
                if len(data) != meta.st_size:
                    report(rel, 0, "changed-during-scan")
                    continue
                if rel in BINARY_ASSETS:
                    if hashlib.sha256(data).hexdigest() != BINARY_ASSETS[rel]:
                        report(rel, 0, "asset-digest")
                    continue
                if b"\x00" in data:
                    report(rel, 0, "binary")
                    continue
                try:
                    data.decode("utf-8")
                except UnicodeError:
                    report(rel, 0, "non-utf8")
                    continue
                for kind, pattern in PATTERNS:
                    match = pattern.search(data)
                    if not match:
                        continue
                    digest = hashlib.sha256(data.replace(b"\r\n", b"\n")).hexdigest()
                    if UPSTREAM_EXAMPLES.get(rel) != (kind, digest):
                        # A match may include the newline preceding a declaration.
                        pos = match.start() + len(match[0]) - len(match[0].lstrip())
                        report(rel, 1 + data.count(b"\n", 0, pos), kind)
                for term in terms:
                    start = data.find(term)
                    if start >= 0:
                        report(rel, 1 + data.count(b"\n", 0, start), "private-term")
            except OSError:
                report(rel, 0, "unreadable")

    try:
        visit(root)
    except OverflowError as exc:
        report(".", 0, str(exc))
    except (OSError, RecursionError):
        report(".", 0, "unreadable")
    if not count:
        report(".", 0, "empty-tree")
    return int(bool(issues))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", type=Path, nargs="?", default=Path("."))
    parser.add_argument("--deny-file", type=Path, help="External UTF-8 file, one literal per line")
    args = parser.parse_args()
    try:
        root = args.root.resolve(strict=True)
        if not root.is_dir() or ".git" in root.parts or args.root.is_symlink():
            raise ValueError
        terms = ()
        if args.deny_file:
            if ".git" in args.deny_file.parts or args.deny_file.absolute().is_relative_to(root):
                raise ValueError
            path = args.deny_file.resolve(strict=True)
            if path.is_relative_to(root) or ".git" in path.parts or not path.is_file():
                raise ValueError
            terms = tuple(s.encode() for s in path.read_text("utf-8-sig").splitlines() if s)
            if not terms:
                raise ValueError
    except (ValueError, OSError, RuntimeError):
        print(".:0:invalid-input", file=sys.stderr)
        return 2
    return scan(root, terms)


if __name__ == "__main__":
    sys.exit(main())
