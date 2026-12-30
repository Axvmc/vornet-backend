"""Tool registry."""

from vornet_agent.tools.builtin import calculate, get_current_time
from vornet_agent.tools.memory import recall_memory, save_memory
from vornet_agent.network.tools import (
    diagnose_device,
    get_device_health,
    get_running_config,
    list_alerts,
    list_devices,
    propose_and_apply_config_change,
    rollback_device_config,
    test_device_ssh,
)
from vornet_agent.network.ticket_tools import (
    get_ticket,
    list_tickets,
    reply_ticket,
    triage_ticket,
)
from vornet_agent.network.alert_tools import escalate_alert, resolve_alert

TOOLS = [
    get_current_time,
    calculate,
    save_memory,
    recall_memory,
    list_devices,
    list_alerts,
    diagnose_device,
    get_device_health,
    get_running_config,
    propose_and_apply_config_change,
    rollback_device_config,
    test_device_ssh,
    resolve_alert,
    escalate_alert,
    list_tickets,
    get_ticket,
    triage_ticket,
    reply_ticket,
]

__all__ = ["TOOLS"]