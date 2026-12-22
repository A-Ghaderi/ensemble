async def notify(to: str, id: str) -> bool:
    return bool(to and id)
