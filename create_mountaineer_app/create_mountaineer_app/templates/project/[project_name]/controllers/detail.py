{% if create_stub_files %}
from fastapi import Depends
from iceaxe import DBConnection
from iceaxe.mountaineer import DatabaseDependencies
from mountaineer import APIException, ControllerBase, Metadata, RenderBase, sideeffect
from pydantic import BaseModel

from {{project_name}} import models
from {{project_name}}.database_setup import (
    DatabaseSetupRequired,
    get_database_setup_required,
)


class NotFoundException(APIException):
    status_code = 404
    detail = "Detail item not found"


class UpdateTextRequest(BaseModel):
    description: str


class DetailRender(RenderBase):
    id: int | None = None
    description: str | None = None
    database_setup_required: DatabaseSetupRequired | None = None


class DetailController(ControllerBase):
    url = "/detail/{detail_id}/"
    view_path = "/app/detail/page.tsx"

    def __init__(self):
        super().__init__()

    async def render(
        self,
        detail_id: int,
        session: DBConnection = Depends(DatabaseDependencies.get_db_connection),
        database_setup_required: DatabaseSetupRequired | None = Depends(
            get_database_setup_required
        ),
    ) -> DetailRender:
        if database_setup_required:
            return DetailRender(
                database_setup_required=database_setup_required,
                metadata=Metadata(title="Database Setup Required"),
            )

        detail_item = await session.get(models.DetailItem, detail_id)
        if not detail_item:
            raise NotFoundException()

        return DetailRender(
            id=detail_item.id,
            description=detail_item.description,
            metadata=Metadata(title=f"Detail: {detail_id}"),
        )

    @sideeffect
    async def update_text(
        self,
        detail_id: int,
        payload: UpdateTextRequest,
        session: DBConnection = Depends(DatabaseDependencies.get_db_connection),
    ) -> None:
        detail_item = await session.get(models.DetailItem, detail_id)
        if not detail_item:
            raise NotFoundException()

        detail_item.description = payload.description
        await session.update([detail_item])
{% endif %}
