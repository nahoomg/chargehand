"""A stand-in for gitleaks in tests of the secrets gate's own logic (SPEC §6.6).

FAKE_GITLEAKS_VERSION is what `gitleaks version` prints, and FAKE_GITLEAKS_EXIT the exit
code of a scan. Exit 7 writes one redacted finding to --report-path. Each call appends its
argv, working directory and git variables to FAKE_GITLEAKS_LOG.
"""

import json
import os
import sys
from pathlib import Path


def main() -> int:
    args = sys.argv[1:]
    log = os.environ.get("FAKE_GITLEAKS_LOG")
    if log:
        git_env = {k: v for k, v in os.environ.items() if k.startswith("GIT")}
        record = {"argv": args, "cwd": str(Path.cwd()), "env": git_env}
        with Path(log).open("a") as f:
            f.write(json.dumps(record) + "\n")
    if args[:1] == ["version"]:
        print(os.environ.get("FAKE_GITLEAKS_VERSION", "8.16.1"))
        return 0
    code = int(os.environ.get("FAKE_GITLEAKS_EXIT", "0"))
    findings = []
    if code == 7:
        finding = {"RuleID": "aws-access-token", "File": "config.py", "StartLine": 1}
        findings.append({**finding, "Commit": "0123456789abcdef", "Secret": "REDACTED"})
    Path(args[args.index("--report-path") + 1]).write_text(json.dumps(findings))
    print("fake gitleaks: scanned", file=sys.stderr)
    return code


if __name__ == "__main__":
    sys.exit(main())
