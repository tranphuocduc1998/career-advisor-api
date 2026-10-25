# app/routers/geo.py
from uuid import UUID
from fastapi import APIRouter
from pydantic import BaseModel
from app.db.data_loader import load_provinces_with_campus, load_wards_with_campus

router = APIRouter(prefix="/api/v1/geo", tags=["Địa lý"])


class GeoUnit(BaseModel):
    id: str
    name: str


@router.get("/provinces", response_model=list[GeoUnit],
            summary="Tỉnh/Thành phố có trường đào tạo")
async def list_provinces():
    return await load_provinces_with_campus()


@router.get("/provinces/{province_id}/wards", response_model=list[GeoUnit],
            summary="Phường/Xã có trường thuộc một tỉnh/thành")
async def list_wards(province_id: UUID):
    return await load_wards_with_campus(str(province_id))