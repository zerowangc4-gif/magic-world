"""策略门：只做规则判断，不执行任何外部动作。

本地允许动作：local-create、local-modify、local-test、network-read。
默认需要显式授权的动作：real-money、irreversible-delete、secrets-export、
permission-expand、external-publish、external-commit、external-account。

对需要授权的动作，只有提供非空 ``authorization_ref`` 才判定为 allowed。
未知动作一律拒绝（即使提供了 authorization_ref）。
"""

from __future__ import annotations

from typing import Any

LOCAL_ACTIONS = (
    "local-create",
    "local-modify",
    "local-test",
    "network-read",
)
GATED_ACTIONS = (
    "real-money",
    "irreversible-delete",
    "secrets-export",
    "permission-expand",
    "external-publish",
    "external-commit",
    "external-account",
)
ALLOWED_LOCAL = frozenset(LOCAL_ACTIONS)
NEEDS_AUTHORIZATION = frozenset(GATED_ACTIONS)
ACTIONS = ALLOWED_LOCAL | NEEDS_AUTHORIZATION

ACTION_DESCRIPTIONS = {
    "local-create": "在本地工作区创建文件或数据",
    "local-modify": "在本地工作区修改文件或数据",
    "local-test": "运行本地测试或校验",
    "network-read": "只读网络调研（不发送内容、不创建账户、不涉及资金）",
    "real-money": "真实资金支付、收款或任何资金交易",
    "irreversible-delete": "不可逆删除",
    "secrets-export": "把密钥或私密凭证外传",
    "permission-expand": "扩大任何外部账户或系统的权限",
    "external-publish": "对外发布内容、上线部署或公开发布仓库",
    "external-commit": "代表用户或世界对外作出承诺",
    "external-account": "开通或创建外部账户、支付渠道或身份",
}


def evaluate(action: str, authorization_ref: str | None = None) -> dict[str, Any]:
    """对单个动作做规则判定，返回判定字典（不产生任何副作用）。

    返回字段：action、decision（allowed / needs_authorization / denied）、
    allowed、requires_authorization、authorization_ref、reason、rule_only。
    """
    normalized_action = action.strip() if isinstance(action, str) else ""
    reference = authorization_ref.strip() if isinstance(authorization_ref, str) else ""

    if normalized_action in ALLOWED_LOCAL:
        return {
            "action": normalized_action,
            "decision": "allowed",
            "allowed": True,
            "requires_authorization": False,
            "authorization_ref": reference or None,
            "reason": f"本地/只读动作（{ACTION_DESCRIPTIONS[normalized_action]}），策略允许，无需额外授权。",
            "rule_only": True,
        }

    if normalized_action in NEEDS_AUTHORIZATION:
        if reference:
            return {
                "action": normalized_action,
                "decision": "allowed",
                "allowed": True,
                "requires_authorization": True,
                "authorization_ref": reference,
                "reason": (
                    f"动作 {normalized_action}（{ACTION_DESCRIPTIONS[normalized_action]}）默认需要授权；"
                    "已提供非空 authorization_ref，规则判定为 allowed。"
                ),
                "rule_only": True,
            }
        return {
            "action": normalized_action,
            "decision": "needs_authorization",
            "allowed": False,
            "requires_authorization": True,
            "authorization_ref": None,
            "reason": (
                f"动作 {normalized_action}（{ACTION_DESCRIPTIONS[normalized_action]}）默认需要显式授权；"
                "请提供非空 --authorization-ref 后再执行。"
            ),
            "rule_only": True,
        }

    return {
        "action": normalized_action,
        "decision": "denied",
        "allowed": False,
        "requires_authorization": False,
        "authorization_ref": reference or None,
        "reason": f"未知动作 {normalized_action or '(空)'}：策略门拒绝。允许的动作：{', '.join(sorted(ACTIONS))}。",
        "rule_only": True,
    }

