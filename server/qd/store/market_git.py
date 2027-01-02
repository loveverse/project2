"""专用行情仓。临时索引只接收清单列出的文件，不读取代码仓的工作树或暂存区。"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path

from qd.config import ROOT

DAILY = "main"
FIVE = "five"
_ALLOWED = {
    DAILY: r"manifest\.json|(?:daily_bars|adj_factors)/[0-9-]{10}-[0-9a-f]{64}\.parquet"
    r"|(?:stock_basic|trade_calendar)/all-[0-9a-f]{64}\.parquet",
    FIVE: r"candidate\.json|cross-check\.json|unresolved\.csv"
    r"|(?:candidate|stock_days)/[0-9-]{10}-[0-9a-f]{64}\.parquet",
}


_ALLOWED[DAILY] += rf"|five/(?:{_ALLOWED[FIVE]})"


class TransportError(RuntimeError):
    """Git 失败。网络响应及命令参数可能含敏感信息，不转发到日志。"""


def _run(args, cwd, *, data=None, env=None, timeout=180):
    clean = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    clean.update(GIT_TERMINAL_PROMPT="0", GH_PROMPT_DISABLED="1", GH_HOST="github.com")
    try:
        proc = subprocess.run(
            args,
            cwd=cwd,
            env={**clean, **(env or {})},
            input=data,
            capture_output=True,
            check=True,
            timeout=timeout,
        )
    except (OSError, subprocess.SubprocessError):
        raise TransportError(f"{args[0]} 操作失败，请检查安装、登录、网络和仓库权限") from None
    return proc.stdout.decode("utf-8").strip()


def private_url(repo: str) -> str:
    if not re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9-]*/[a-zA-Z0-9_][a-zA-Z0-9_.-]*", repo):
        raise ValueError("仅支持 GitHub 的 owner/repo 格式")
    result = json.loads(
        _run(
            ["gh", "api", "--hostname", "github.com", f"repos/{repo}"],
            ROOT,
            timeout=20,
        )
    )
    if (
        result.get("visibility") != "private"
        or result.get("private") is not True
        or result.get("full_name", "").lower() != repo.lower()
    ):
        raise ValueError("未核实为指定的 GitHub 私有仓，禁止同步")
    return f"https://github.com/{repo}.git"


class MarketGit:
    def __init__(self, path: Path, branch: str, repo: str = ""):
        self.path = path.resolve()
        if self.path == ROOT or ROOT in self.path.parents or branch != DAILY:
            raise ValueError("请使用代码仓外的独立行情仓")
        self.ref = f"refs/heads/{branch}"
        self.branch = branch
        self.repo = repo
        self.metadata = self.path / ".git"
        marker = self.metadata / "qd-market-v1"
        if self.metadata.is_symlink():
            raise ValueError("行情仓目录不可为链接")
        if not marker.is_file():
            self.path.mkdir(parents=True, exist_ok=True)
            if self.metadata.exists() or self.metadata.is_symlink():
                raise ValueError("拒绝接管其他 Git 仓库")
            if any(self.path.iterdir()) and (
                not (self.path / "manifest.json").is_file()
                or any(
                    p.is_symlink()
                    or (
                        p.is_file() and not re.fullmatch(_ALLOWED[DAILY], p.relative_to(self.path).as_posix())
                    )
                    for p in self.path.rglob("*")
                )
            ):
                raise ValueError("数据目录存在非行情文件或链接")
            _run(["git", "init", "--initial-branch=main", "."], self.path)
            marker.touch()
        if self.git("symbolic-ref", "HEAD") != "refs/heads/main":
            raise ValueError("行情仓须位于 main 分支")
        self.initial = self.head()
        if branch == DAILY and self.initial:
            self.check_clean()

    def check_clean(self):
        if self.git("status", "--porcelain", "--untracked-files=all", "--ignored"):
            raise ValueError("行情仓存在本地改动，已停止同步并保留工作区")

    def git(self, *args, work=None, data=None):
        env = {}
        if work:
            env = {"GIT_INDEX_FILE": str(work.parent / "index"), "GIT_WORK_TREE": str(work)}
        return _run(
            [
                "git",
                f"--git-dir={self.metadata}",
                "-c",
                "core.autocrlf=false",
                "-c",
                "user.name=QD Market",
                "-c",
                "user.email=market@localhost",
                "-c",
                "credential.helper=",
                "-c",
                "credential.helper=!gh auth git-credential",
                "-c",
                "http.followRedirects=false",
                *args,
            ],
            work or self.path,
            env=env,
            data=data,
            timeout=1800 if args[0] in ("push", "fetch") else 180,
        )

    def head(self):
        return self.git("for-each-ref", "--format=%(objectname)", self.ref)

    def fetch(self):
        if not self.repo:
            return self.head()
        url = private_url(self.repo)
        heads = self.git("ls-remote", "--heads", url)
        refs = {line.split()[1] for line in heads.splitlines()}
        if refs - {"refs/heads/main"}:
            raise ValueError("远端存在非行情分支，需使用独立数据仓")
        if self.ref not in refs:
            return ""
        self.git("fetch", "--no-tags", "--no-recurse-submodules", url, self.ref)
        return self.git("rev-parse", "FETCH_HEAD")

    def checkout(self, commit, work):
        entries = self.git("ls-tree", "-rz", commit).rstrip("\x00").split("\x00")
        names = set()
        for entry in entries:
            meta, _, name = entry.partition("\t")
            if not meta.startswith("100644 blob ") or not re.fullmatch(_ALLOWED[self.branch], name):
                raise ValueError("远端包含非行情文件、链接或无效路径")
            names.add(name)
        self.git("read-tree", commit, work=work)
        self.git("checkout-index", "--all", work=work)
        return names

    def publish(self, work, names, base):
        if not names or any(not re.fullmatch(_ALLOWED[self.branch], name) for name in names):
            raise ValueError("拒绝发布清单外的文件")
        if any(
            p.is_symlink() or (p.is_file() and p.relative_to(work).as_posix() not in names)
            for p in work.rglob("*")
        ):
            raise ValueError("暂存目录混入链接或非行情文件")
        self.git("read-tree", "--empty", work=work)
        self.git(
            "update-index",
            "--add",
            "-z",
            "--stdin",
            work=work,
            data=b"".join(n.encode() + b"\0" for n in sorted(names)),
        )
        # 日线更新时直接复用目录树，避免重写近 1 GB 的分钟文件。
        if base and not (work / "five").exists() and self.git("ls-tree", base, "five"):
            self.git("read-tree", "--prefix=five/", f"{base}:five", work=work)
        tree = self.git("write-tree", work=work)
        if base and self.git("rev-parse", f"{base}^{{tree}}") == tree:
            commit = base
        else:
            parent = ["-p", base] if base else []
            commit = self.git("commit-tree", tree, *parent, "-m", f"QD {self.branch}")
            if self.repo:
                url = private_url(self.repo)
                self.git("push", "--no-follow-tags", url, f"{commit}:{self.ref}")
        self.accept(commit)
        return commit

    def accept(self, commit):
        if not commit or commit == self.initial:
            return
        if self.head() != self.initial:
            raise ValueError("本机行情分支已改变，请重试")
        if self.branch == DAILY:
            if self.initial:
                self.check_clean()
                self.git("read-tree", "-m", "-u", self.initial, commit)
            elif not any(p.name != ".git" for p in self.path.iterdir()):
                self.git("read-tree", "--empty")
                self.git("read-tree", "-m", "-u", commit)
            else:
                # 允许首次接管完全一致的 daily-export 文件，不覆盖任何本机内容。
                env = {"GIT_INDEX_FILE": str(self.metadata / "initial-index")}

                def check(*args):
                    return _run(["git", *args], self.path, env=env)

                try:
                    check("read-tree", commit)
                    if check("diff", "--name-only") or check("ls-files", "--others"):
                        raise ValueError("已有日线目录与首次提交不一致，保留原数据")
                finally:
                    Path(env["GIT_INDEX_FILE"]).unlink(missing_ok=True)
                self.git("read-tree", commit)
        self.git("update-ref", self.ref, commit, self.initial or "0" * 40)
        self.initial = commit
