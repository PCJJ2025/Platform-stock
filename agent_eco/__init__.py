"""Agent-eco multi-agent trading simulation scaffold."""

from .config import TradingConfig
from .runtime import MultiAgentRuntime, build_demo_runtime

__all__ = ["MultiAgentRuntime", "TradingConfig", "build_demo_runtime"]
