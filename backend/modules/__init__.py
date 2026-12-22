"""Extensible Life & Project Modules registry for Zephaniah."""

from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Dict, List

from backend.config.settings import ZephaniahSettings
from backend.core.events import EventBus
from backend.core.memory import MemoryManager
from backend.core.router import ToolRouter, ToolSpec


class BaseModule(ABC):
    """Base plugin contract for every Zephaniah capability module."""

    module_name: str = "base"

    def __init__(
        self,
        settings: ZephaniahSettings,
        memory: MemoryManager,
        events: EventBus,
        router: ToolRouter,
    ) -> None:
        self.settings = settings
        self.memory = memory
        self.events = events
        self.router = router

    @abstractmethod
    def get_tools(self) -> List[ToolSpec]:
        """Return typed ToolSpec declarations to register with the ToolRouter."""

    async def shutdown(self) -> None:
        """Optional async cleanup hook called on server shutdown."""


def register_all_modules(
    settings: ZephaniahSettings,
    memory: MemoryManager,
    router: ToolRouter,
    events: EventBus,
    smart_lights: object = None,
) -> Dict[str, BaseModule]:
    """Instantiate and register all core modules into the ToolRouter."""
    from backend.modules.daily_os import DailyOSModule
    from backend.modules.dev_studio import DevStudioModule
    from backend.modules.integrations import IntegrationsModule
    from backend.modules.onboarding import OnboardingModule
    from backend.modules.productivity import ProductivityModule
    from backend.modules.smart_home import SmartHomeModule
    from backend.modules.system_control import SystemControlModule

    module_classes = [
        OnboardingModule,
        SystemControlModule,
        DevStudioModule,
        ProductivityModule,
        IntegrationsModule,
        DailyOSModule,
    ]

    instances: Dict[str, BaseModule] = {}
    for cls in module_classes:
        mod = cls(settings=settings, memory=memory, events=events, router=router)
        router.register_many(mod.get_tools())
        instances[mod.module_name] = mod

    smart_mod = SmartHomeModule(
        settings=settings,
        memory=memory,
        events=events,
        router=router,
        smart_lights=smart_lights,  # type: ignore[arg-type]
    )
    router.register_many(smart_mod.get_tools())
    instances[smart_mod.module_name] = smart_mod

    return instances
