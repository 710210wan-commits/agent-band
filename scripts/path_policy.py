"""Path restrictions shared by Git snapshots and the stdlib-only dispatcher."""
import re

SENSITIVE = re.compile(
    r"(^|/)(\.env(?:[.-].*)?|\.npmrc|\.netrc|\.pypirc|\.git-credentials|"
    r"(\.aws|\.ssh|secrets?|credentials?)/.*|id_(rsa|dsa|ecdsa|ed25519)(\..*)?|"
    r"(secrets?|credentials?|service[-_]?account)([.-].*)?|.*\.(pem|key|p12|pfx|jks))$",
    re.I,
)
