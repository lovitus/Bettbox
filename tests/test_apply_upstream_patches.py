"""Exercise scripts/apply-upstream-patches.py against synthetic old and new upstream layouts."""
import importlib.util
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "scripts/apply-upstream-patches.py"
SPEC = importlib.util.spec_from_file_location("apply_upstream_patches", SCRIPT)
APPLY = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(APPLY)

PIN_SUBJECT = "feat(core): add optional persistent pin with auto-unfix threshold for url-test and fallback"
NEXT_SUBJECT = "feat(nodes): add socks5 share links, import comments, and validation"
GIT_ENV = {
    "GIT_AUTHOR_NAME": "builder", "GIT_AUTHOR_EMAIL": "builder@example.com",
    "GIT_COMMITTER_NAME": "builder", "GIT_COMMITTER_EMAIL": "builder@example.com",
    "GIT_CONFIG_NOSYSTEM": "1",
}

OLD_URLTEST = """package outboundgroup

func (u *URLTest) fast(touch bool) (C.Proxy, error) {
\telm, _, shared := u.fastSingle.Do(func() (C.Proxy, error) {
\t\tproxies := u.GetProxies(touch)
\t\tif len(proxies) == 0 {
\t\t\treturn nil, nil
\t\t}

\t\tfast := proxies[0]
\t\treturn fast, nil
\t})
\treturn elm, shared
}
"""
PINNED_URLTEST = OLD_URLTEST.replace("\t\tfast := proxies[0]\n", (
    "\t\tif pinned := u.pinned(proxies); pinned != nil {\n"
    "\t\t\treturn pinned, nil\n"
    "\t\t}\n"
    "\n"
    "\t\tvar (\n"
    "\t\t\tfast         C.Proxy\n"
    "\t\t\tfastNotExist = true\n"
    "\t\t)\n"
    "\t\tfast = proxies[0]\n"
    "\t\t_ = fastNotExist\n"
))
NEW_URLTEST = OLD_URLTEST.replace("\t\tfast := proxies[0]\n", APPLY.SMART_HOOK + "\t\tfast := proxies[0]\n")

OLD_ROUTE = """package route

func getGroupDelay(w http.ResponseWriter, r *http.Request) {
\tif selectAble, ok := proxy.Adapter().(outboundgroup.SelectAble); ok && proxy.Type() != C.Selector {
\t\tselectAble.ForceSet("")
\t\tcachefile.Cache().SetSelected(proxy.Name(), "")
\t}

\tquery := r.URL.Query()
\turl := query.Get("url")
\t_ = url
}
"""
PINNED_ROUTE = OLD_ROUTE.replace(
    '\t\tselectAble.ForceSet("")\n\t\tcachefile.Cache().SetSelected(proxy.Name(), "")\n',
    "\t\tif pinAware, ok := proxy.Adapter().(outboundgroup.PersistentPinAware); !ok || !pinAware.PersistentPin() {\n"
    '\t\t\tselectAble.ForceSet("")\n\t\t\tcachefile.Cache().SetSelected(proxy.Name(), "")\n\t\t}\n')
NEW_ROUTE = """package route

func getGroupDelay(w http.ResponseWriter, r *http.Request) {
\tquery := r.URL.Query()
\turl := query.Get("url")
\t_ = url

\tif query.Get("keep-fixed") != "true" {
\t\tif selectAble, ok := proxy.Adapter().(outboundgroup.SelectAble); ok && proxy.Type() != C.Selector {
\t\t\tselectAble.ForceSet("")
\t\t\tcachefile.Cache().SetSelected(proxy.Name(), "")
\t\t}
\t}
}
"""

OLD_FALLBACK = """package outboundgroup

func (f *Fallback) findAliveProxy(touch bool) C.Proxy {
\tproxies := f.GetProxies(touch)
\tfor _, proxy := range proxies {
\t\tif proxy.AliveForTestUrl(f.testUrl) {
\t\t\treturn proxy
\t\t}
\t}

\t// Keep the first member as the last resort
\t// even when every member is dead,
\t// so callers always receive a proxy.
\treturn proxies[0]
}
"""
PINNED_FALLBACK = OLD_FALLBACK.replace("range proxies {", "range f.pinFirst(proxies) {")
NEW_FALLBACK = OLD_FALLBACK.replace("\t// Keep the first", APPLY.DUPLICATE_FIRST_ALIVE + "\t// Keep the first")

FILES = {"urltest": APPLY.URLTEST, "route": APPLY.ROUTE, "fallback": APPLY.FALLBACK}


def git(cwd, *args):
    return subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True,
                          env={**os.environ, **GIT_ENV}).stdout


def init_repo(root, contents):
    root.mkdir(parents=True)
    git(root, "init", "-q")
    git(root, "config", "core.autocrlf", "false")
    for key, path in FILES.items():
        target = root / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(contents[key], encoding="utf-8", newline="\n")
    git(root, "add", "-A")
    git(root, "commit", "-q", "-m", "Release upstream")
    return root


class Transforms(unittest.TestCase):
    def test_replace_once_rejects_missing_or_ambiguous_context(self):
        with self.assertRaises(SystemExit):
            APPLY.replace_once("abc", "x", "y")
        with self.assertRaises(SystemExit):
            APPLY.replace_once("x x", "x", "y")
        self.assertEqual(APPLY.replace_once("axc", "x", "y"), "ayc")

    def test_smart_pick_is_removed_and_restored_with_alive_guard_after_pin_handling(self):
        self.assertEqual(APPLY.strip_smart_pick(NEW_URLTEST), OLD_URLTEST)
        restored = APPLY.restore_smart_pick(PINNED_URLTEST)
        hook = restored.index("u.smartPick(proxies); pick != nil && pick.AliveForTestUrl(u.testUrl)")
        self.assertLess(restored.index("u.pinned(proxies)"), hook)
        self.assertLess(hook, restored.index(APPLY.SMART_BOUNDARY))
        self.assertIn("u.setFastNode(pick)", restored)
        self.assertNotIn("u.fastNode = pick", restored)

    def test_keep_fixed_force_set_gets_the_persistent_pin_guard(self):
        guarded = APPLY.guard_keep_fixed(NEW_ROUTE)
        self.assertIn('\tif query.Get("keep-fixed") != "true" {\n\t\tif selectAble', guarded)
        self.assertIn(APPLY.PIN_GUARD + '\t\t\t\tselectAble.ForceSet("")\n', guarded)
        self.assertIn('SetSelected(proxy.Name(), "")\n\t\t\t}\n\t\t}\n\t}\n', guarded)

    def test_duplicate_first_alive_block_is_dropped(self):
        self.assertEqual(APPLY.drop_duplicate_first_alive(NEW_FALLBACK), OLD_FALLBACK)


class EndToEnd(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        base = init_repo(self.tmp / "base", {"urltest": OLD_URLTEST, "route": OLD_ROUTE, "fallback": OLD_FALLBACK})
        for key, text in {"urltest": PINNED_URLTEST, "route": PINNED_ROUTE, "fallback": PINNED_FALLBACK}.items():
            (base / FILES[key]).write_text(text, encoding="utf-8", newline="\n")
        git(base, "commit", "-q", "-am", PIN_SUBJECT)
        (base / "core/socks_nodes.go").write_text("package main\n", encoding="utf-8", newline="\n")
        git(base, "add", "-A")
        git(base, "commit", "-q", "-m", NEXT_SUBJECT)
        self.patches = self.tmp / "patches"
        git(base, "format-patch", "-q", "-2", "-o", str(self.patches))
        self.assertEqual([p.name[:5] for p in sorted(self.patches.glob("*.patch"))], ["0001-", "0002-"])

    def run_script(self, repo):
        return subprocess.run([sys.executable, str(SCRIPT), "--patches", str(self.patches)], cwd=repo,
                              capture_output=True, text=True, env={**os.environ, **GIT_ENV})

    def assert_series(self, repo):
        subjects = git(repo, "log", "--reverse", "--format=%s").splitlines()
        self.assertEqual(subjects, ["Release upstream", PIN_SUBJECT, NEXT_SUBJECT])
        pin_files = git(repo, "diff", "--name-only", "HEAD~2", "HEAD~1").split()
        self.assertEqual(sorted(pin_files), sorted(path.as_posix() for path in FILES.values()))
        self.assertEqual(git(repo, "status", "--porcelain"), "")

    def test_reviewed_base_applies_unchanged(self):
        repo = init_repo(self.tmp / "v1.20.3", {"urltest": OLD_URLTEST, "route": OLD_ROUTE, "fallback": OLD_FALLBACK})
        result = self.run_script(repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_series(repo)
        self.assertIn("'amended': []", result.stderr)
        self.assertEqual((repo / APPLY.URLTEST).read_text(encoding="utf-8"), PINNED_URLTEST)
        self.assertEqual((repo / APPLY.ROUTE).read_text(encoding="utf-8"), PINNED_ROUTE)

    def test_v1204_layout_only_drops_duplicate_fallback_block(self):
        repo = init_repo(self.tmp / "v1.20.4", {"urltest": OLD_URLTEST, "route": OLD_ROUTE, "fallback": NEW_FALLBACK})
        result = self.run_script(repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_series(repo)
        self.assertEqual((repo / APPLY.FALLBACK).read_text(encoding="utf-8"), PINNED_FALLBACK)

    def test_v1205_layout_adapts_smart_pick_keep_fixed_and_fallback(self):
        repo = init_repo(self.tmp / "v1.20.5", {"urltest": NEW_URLTEST, "route": NEW_ROUTE, "fallback": NEW_FALLBACK})
        result = self.run_script(repo)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assert_series(repo)
        self.assertEqual((repo / APPLY.URLTEST).read_text(encoding="utf-8"), APPLY.restore_smart_pick(PINNED_URLTEST))
        self.assertEqual((repo / APPLY.ROUTE).read_text(encoding="utf-8"), APPLY.guard_keep_fixed(NEW_ROUTE))
        self.assertEqual((repo / APPLY.FALLBACK).read_text(encoding="utf-8"), PINNED_FALLBACK)

    def test_unreviewed_smart_pick_shape_fails_before_any_commit(self):
        changed = NEW_URLTEST.replace("u.fastNode = pick", "u.fastNode = pick // changed")
        repo = init_repo(self.tmp / "future", {"urltest": changed, "route": NEW_ROUTE, "fallback": NEW_FALLBACK})
        result = self.run_script(repo)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Unexpected upstream context", result.stderr)
        self.assertEqual(git(repo, "log", "--format=%s").splitlines(), ["Release upstream"])


if __name__ == "__main__":
    unittest.main()
