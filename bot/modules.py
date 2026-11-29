"""Which feature cogs are switched on."""


def enabled_cogs(*, enable_recruit: bool, enable_schedule: bool) -> list[str]:
    """Chat is always on. Recruitment and scheduling are optional."""
    names = ["chat"]
    if enable_recruit:
        names.append("recruit")
    if enable_schedule:
        names.append("schedule")
    return names
