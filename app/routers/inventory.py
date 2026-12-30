# backend/routers/inventory.py
from typing import List, Optional
import json
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException, UploadFile, File as UploadFileField, Form, Query
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import or_, func, cast, String
from pydantic import BaseModel, ConfigDict

from ..deps import require_admin
from ..services.inventory_service import measurement, stock_length, length_snapshot
from ..config import settings
from ..services.file_storage import save_uploaded_file
from ..database import get_db
from ..models import (
    WorkCenter,
    WorkCenterStatus,
    OperationType,
    Location,
    ItemCategory,
    MaterialProfile,
    Supplier,
    Lot,
    StockItem,
    StockTransaction,
    ProcessBatch,
    ItemType,
    TransactionType,
    BatchStatus,
    DieComponent
)
from ..schemas.inventory import (
    ItemCategoryCreate, ItemCategoryRead, ItemCategoryUpdate,
    MaterialProfileCreate, MaterialProfileRead, MaterialProfileUpdate,
    LocationCreate, LocationRead, LocationUpdate,
    LotCreate, LotRead,
    StockItemCreate, StockItemRead, StockItemPaginatedRead,
    StockTransactionRead,
    ProcessBatchCreate, ProcessBatchRead,
    CutSteelRequest, CutSteelResponse,
    CompleteBatchRequest, CompleteBatchResponse,
    MaterialProfileSummaryRead
)
from ..services.inventory_service import cut_steel_generate_wip, complete_process_batch

router = APIRouter(prefix="/inventory", tags=["Inventory"])

# =========================
# WorkCenter & Base Schemas
# =========================

class OperationTypeNested(BaseModel):
    id: int
    code: str
    name: str
    model_config = ConfigDict(from_attributes=True)

class WorkCenterBase(BaseModel):
    name: str
    status: WorkCenterStatus = WorkCenterStatus.Available
    capacity_per_hour: Optional[int] = None
    setup_time_minutes: Optional[int] = None
    cost_per_hour: Optional[float] = None

class WorkCenterCreate(WorkCenterBase):
    operation_type_ids: List[int] = []

class WorkCenterUpdate(BaseModel):
    name: Optional[str] = None
    status: Optional[WorkCenterStatus] = None
    capacity_per_hour: Optional[int] = None
    setup_time_minutes: Optional[int] = None
    cost_per_hour: Optional[float] = None
    operation_type_ids: Optional[List[int]] = None

class WorkCenterRead(WorkCenterBase):
    id: int
    created_at: datetime
    operation_types: List[OperationTypeNested] = []
    model_config = ConfigDict(from_attributes=True)

class FileRead(BaseModel):
    id: int
    original_name: str
    storage_path: str
    mime_type: str
    size_bytes: int
    created_at: datetime
    model_config = ConfigDict(from_attributes=True)

# =========================
# Work Centers
# =========================

@router.get("/work-centers", response_model=List[WorkCenterRead])
def list_work_centers(db: Session = Depends(get_db)):
    return (
        db.query(WorkCenter)
        .options(joinedload(WorkCenter.operation_types))
        .order_by(WorkCenter.name)
        .all()
    )

@router.post("/work-centers", response_model=WorkCenterRead, status_code=201)
def create_work_center(payload: WorkCenterCreate, db: Session = Depends(get_db)):
    wc = WorkCenter(
        name=payload.name,
        status=payload.status,
        capacity_per_hour=payload.capacity_per_hour,
        setup_time_minutes=payload.setup_time_minutes,
        cost_per_hour=payload.cost_per_hour,
    )
    if payload.operation_type_ids:
        ots = db.query(OperationType).filter(OperationType.id.in_(payload.operation_type_ids)).all()
        wc.operation_types = ots
    db.add(wc)
    db.flush()
    
    from ..models import LocationType
    # Automatically generate paired inventory location
    loc = Location(
        name=f"{wc.name} Location",
        location_type=LocationType.WORK_CENTER,
        work_center_id=wc.id,
        is_active=True
    )
    db.add(loc)
    
    db.commit()
    db.refresh(wc)
    db.refresh(wc, attribute_names=["operation_types"])
    return wc

@router.delete("/work-centers/{id}", status_code=204)
def delete_work_center(id: int, db: Session = Depends(get_db)):
    wc = db.query(WorkCenter).get(id)
    if not wc:
        raise HTTPException(status_code=404, detail="Work center not found")
        
    loc = db.query(Location).filter(Location.work_center_id == id).first()
    if loc:
        # Check for active WIP stock
        if db.query(StockItem).filter(StockItem.location_id == loc.id).first():
            raise HTTPException(
                status_code=400, 
                detail="Cannot delete work center: active stock exists in its location. Move the stock first."
            )
        db.delete(loc)
        
    db.delete(wc)
    db.commit()
    return

@router.patch("/work-centers/{id}", response_model=WorkCenterRead)
def update_work_center(id: int, payload: WorkCenterUpdate, db: Session = Depends(get_db)):
    wc = db.query(WorkCenter).options(joinedload(WorkCenter.operation_types)).get(id)
    if not wc:
        raise HTTPException(status_code=404, detail="Work center not found")

    data = payload.model_dump(exclude_unset=True)
    
    # Synchronize Location name if WorkCenter name changes
    if "name" in data and data["name"] != wc.name:
        loc = db.query(Location).filter(Location.work_center_id == id).first()
        if loc:
            loc.name = f"{data['name']} Location"

    for field in ["name", "status", "capacity_per_hour", "setup_time_minutes", "cost_per_hour"]:
        if field in data:
            setattr(wc, field, data[field])

    if "operation_type_ids" in data:
        ids = data["operation_type_ids"] or []
        ots = db.query(OperationType).filter(OperationType.id.in_(ids)).all() if ids else []
        wc.operation_types = ots

    db.commit()
    db.refresh(wc)
    db.refresh(wc, attribute_names=["operation_types"])
    return wc

# =========================
# Location
# =========================

@router.get("/locations", response_model=List[LocationRead])
def list_locations(db: Session = Depends(get_db)):
    return db.query(Location).all()

@router.post("/locations", response_model=LocationRead, status_code=201)
def create_location(payload: LocationCreate, db: Session = Depends(get_db)):
    loc = Location(**payload.model_dump())
    db.add(loc)
    db.commit()
    db.refresh(loc)
    return loc

@router.patch("/locations/{id}", response_model=LocationRead)
def update_location(id: int, payload: LocationUpdate, db: Session = Depends(get_db)):
    loc = db.query(Location).get(id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")
    
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(loc, field, value)
        
    db.commit()
    db.refresh(loc)
    return loc

@router.delete("/locations/{id}", status_code=204)
def delete_location(id: int, db: Session = Depends(get_db)):
    loc = db.query(Location).get(id)
    if not loc:
        raise HTTPException(status_code=404, detail="Location not found")
    
    # Check if used in StockItems
    if db.query(StockItem).filter(StockItem.location_id == id).first():
        raise HTTPException(status_code=400, detail="Cannot delete location: it is assigned to one or more stock items.")
        
    db.delete(loc)
    db.commit()
    return

# =========================
# ItemCategory
# =========================

@router.get("/categories", response_model=List[ItemCategoryRead])
def list_categories(db: Session = Depends(get_db)):
    return db.query(ItemCategory).all()

@router.post("/categories", response_model=ItemCategoryRead, status_code=201)
def create_category(payload: ItemCategoryCreate, db: Session = Depends(get_db)):
    cat = ItemCategory(**payload.model_dump())
    db.add(cat)
    db.commit()
    db.refresh(cat)
    return cat

@router.patch("/categories/{id}", response_model=ItemCategoryRead)
def update_category(id: int, payload: ItemCategoryUpdate, db: Session = Depends(get_db)):
    cat = db.query(ItemCategory).get(id)
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found")
        
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(cat, field, value)
        
    db.commit()
    db.refresh(cat)
    return cat

@router.delete("/categories/{id}", status_code=204)
def delete_category(id: int, db: Session = Depends(get_db)):
    cat = db.query(ItemCategory).get(id)
    if not cat:
        raise HTTPException(status_code=404, detail="Category not found")
        
    if db.query(StockItem).filter(StockItem.category_id == id).first():
        raise HTTPException(status_code=400, detail="Cannot delete category: it is assigned to one or more stock items.")
        
    db.delete(cat)
    db.commit()
    return

# =========================
# MaterialProfile
# =========================

@router.get("/material-profiles", response_model=List[MaterialProfileRead])
def list_material_profiles(
    category_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    query = db.query(MaterialProfile).options(joinedload(MaterialProfile.category))
    if category_id is not None:
        query = query.filter(MaterialProfile.category_id == category_id)
    return query.order_by(MaterialProfile.display_name).all()

@router.post("/material-profiles", response_model=MaterialProfileRead, status_code=201)
def create_material_profile(payload: MaterialProfileCreate, db: Session = Depends(get_db)):
    # Validate category exists
    cat = db.query(ItemCategory).get(payload.category_id)
    if not cat:
        raise HTTPException(status_code=400, detail="Category not found.")
    
    mp = MaterialProfile(**payload.model_dump())
    db.add(mp)
    db.commit()
    db.refresh(mp)
    return db.query(MaterialProfile).options(joinedload(MaterialProfile.category)).get(mp.id)

@router.patch("/material-profiles/{id}", response_model=MaterialProfileRead)
def update_material_profile(id: int, payload: MaterialProfileUpdate, db: Session = Depends(get_db)):
    mp = db.query(MaterialProfile).get(id)
    if not mp:
        raise HTTPException(status_code=404, detail="Material profile not found")
    
    data = payload.model_dump(exclude_unset=True)
    for field, value in data.items():
        setattr(mp, field, value)
    
    db.commit()
    db.refresh(mp)
    return db.query(MaterialProfile).options(joinedload(MaterialProfile.category)).get(mp.id)

@router.delete("/material-profiles/{id}", status_code=204)
def delete_material_profile(id: int, db: Session = Depends(get_db)):
    mp = db.query(MaterialProfile).get(id)
    if not mp:
        raise HTTPException(status_code=404, detail="Material profile not found")
    
    if db.query(Lot).filter(Lot.material_profile_id == id).first():
        raise HTTPException(status_code=400, detail="Cannot delete profile: it is assigned to one or more lots.")
    
    if db.query(DieComponent).filter(DieComponent.material_profile_id == id).first():
        raise HTTPException(status_code=400, detail="Cannot delete profile: it is assigned to one or more die components.")
    
    db.delete(mp)
    db.commit()
    return

# =========================
# Lots
# =========================

@router.get("/lots", response_model=List[LotRead])
def list_lots(
    lot_number: Optional[str] = None,
    certificate_number: Optional[str] = None,
    db: Session = Depends(get_db),
):
    query = db.query(Lot).options(
        joinedload(Lot.supplier),
        joinedload(Lot.material_profile).joinedload(MaterialProfile.category),
        joinedload(Lot.files),
        joinedload(Lot.stock_items)
    )
    if lot_number:
        query = query.filter(Lot.lot_number.ilike(f"%{lot_number}%"))
    if certificate_number:
        query = query.filter(Lot.certificate_number.ilike(f"%{certificate_number}%"))
    return query.order_by(Lot.receive_date.desc()).all()

@router.post("/lots", response_model=LotRead, status_code=201)
def create_lot(
    payload: str = Form(...),
    certificate_files: List[UploadFile] = UploadFileField([]),
    db: Session = Depends(get_db),
):
    try:
        data = json.loads(payload)
        p = LotCreate.model_validate(data)
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"Invalid payload: {e}")

    # Auto-generate lot number if not provided
    if p.lot_number:
        lot_number = p.lot_number
    else:
        last_lot = db.query(Lot).order_by(Lot.id.desc()).first()
        if last_lot and last_lot.lot_number and last_lot.lot_number.startswith("LOT-"):
            try:
                last_num = int(last_lot.lot_number.split("-")[1])
                lot_number = f"LOT-{last_num + 1}"
            except ValueError:
                lot_number = f"LOT-{last_lot.id + 1}"
        else:
            lot_number = f"LOT-{(last_lot.id + 1) if last_lot else 1}"

    try:
        lot_data = p.model_dump()
        lot_data["lot_number"] = lot_number
        lot = Lot(**lot_data)
        db.add(lot)
        db.flush()

        for f in certificate_files or []:
            save_uploaded_file(db=db, upload=f, entity_type="lot", entity_id=lot.id)

        db.commit()
    except Exception as e:
        db.rollback()
        raise HTTPException(status_code=500, detail=f"Create lot failed: {e}")

    return db.query(Lot).options(
        joinedload(Lot.supplier),
        joinedload(Lot.material_profile).joinedload(MaterialProfile.category),
        joinedload(Lot.files),
        joinedload(Lot.stock_items)
    ).get(lot.id)

# =========================
# StockItems
# =========================

class DieAssignment(BaseModel):
    die_number: str
    component: str


class ListedStockItem(StockItemRead):
    die_assignments: list[DieAssignment] = []


@router.get("/stock-items", response_model=List[ListedStockItem])
def list_stock_items(
    item_type: Optional[str] = None,
    category_id: Optional[int] = None,
    lot_id: Optional[int] = None,
    db: Session = Depends(get_db),
):
    query = db.query(StockItem).options(
        joinedload(StockItem.category),
        joinedload(StockItem.lot).joinedload(Lot.material_profile),
        joinedload(StockItem.lot).joinedload(Lot.supplier),
        joinedload(StockItem.location)
    )
    if item_type:
        query = query.filter(StockItem.item_type == ItemType(item_type))
    if category_id:
        query = query.filter(StockItem.category_id == category_id)
    if lot_id:
        query = query.filter(StockItem.lot_id == lot_id).options(
            joinedload(StockItem.die_components).joinedload(DieComponent.die),
            joinedload(StockItem.die_components).joinedload(DieComponent.component_type),
        )
        rows = []
        for item in query.all():
            row = ListedStockItem.model_validate(item)
            if item.item_type == ItemType.WIP:
                row.die_assignments = [
                    DieAssignment(die_number=dc.die.die_number, component=dc.component_type.name)
                    for dc in item.die_components if dc.die and dc.component_type
                ]
            rows.append(row)
        return rows
        
    return query.all()

@router.get("/stock-items-paginated", response_model=StockItemPaginatedRead)
def list_stock_items_paginated(
    skip: int = 0,
    limit: int = 20,
    search: Optional[str] = None,
    item_type: Optional[str] = None,
    category_id: Optional[int] = None,
    location_id: Optional[int] = None,
    min_quantity: Optional[float] = None,
    max_quantity: Optional[float] = None,
    attributes_search: Optional[str] = None,
    db: Session = Depends(get_db),
):
    query = db.query(StockItem).options(
        joinedload(StockItem.category),
        joinedload(StockItem.lot).joinedload(Lot.material_profile),
        joinedload(StockItem.location)
    )
    
    if search:
        search_filter = []
        if search.isdigit():
            search_filter.append(StockItem.id == int(search))
        search_filter.append(StockItem.lot.has(Lot.lot_number.ilike(f"%{search}%")))
        query = query.filter(or_(*search_filter))
        
    if item_type:
        query = query.filter(StockItem.item_type == ItemType(item_type))
    if category_id:
        query = query.filter(StockItem.category_id == category_id)
    if location_id:
        query = query.filter(StockItem.location_id == location_id)
    if min_quantity is not None:
        query = query.filter(StockItem.quantity >= min_quantity)
    if max_quantity is not None:
        query = query.filter(StockItem.quantity <= max_quantity)
    if attributes_search:
        query = query.filter(cast(StockItem.attributes, String).ilike(f"%{attributes_search}%"))
        
    total = query.count()
    items = query.order_by(StockItem.id.desc()).offset(skip).limit(limit).all()
    
    return {"items": items, "total": total}

@router.get("/summary/material-profiles", response_model=List[MaterialProfileSummaryRead])
def get_material_profile_summaries(db: Session = Depends(get_db)):
    # Calculate sum of quantity per material profile for active RAW_MATERIAL stock items
    results = (
        db.query(
            MaterialProfile.id.label("material_profile_id"),
            MaterialProfile.display_name,
            MaterialProfile.attributes,
            ItemCategory.name.label("category_name"),
            ItemCategory.base_uom,
            func.sum(StockItem.quantity).label("total_quantity")
        )
        .join(Lot, StockItem.lot_id == Lot.id)
        .join(MaterialProfile, Lot.material_profile_id == MaterialProfile.id)
        .join(ItemCategory, MaterialProfile.category_id == ItemCategory.id)
        .filter(StockItem.is_active == True)
        .filter(StockItem.item_type == ItemType.RAW_MATERIAL)
        .group_by(
            MaterialProfile.id,
            MaterialProfile.display_name,
            MaterialProfile.attributes,
            ItemCategory.name,
            ItemCategory.base_uom
        )
        .all()
    )
    
    return [
        {
            "material_profile_id": r.material_profile_id,
            "display_name": r.display_name,
            "attributes": r.attributes,
            "category_name": r.category_name,
            "base_uom": r.base_uom,
            "total_quantity": float(r.total_quantity or 0.0)
        }
        for r in results
    ]

@router.post("/stock-items", response_model=StockItemRead, status_code=201)
def create_stock_item(payload: StockItemCreate, db: Session = Depends(get_db)):
    measurement(payload.quantity, "Miktar")
    item = StockItem(**payload.model_dump())
    length = stock_length(item.attributes)
    if length is not None:
        if not length:
            raise HTTPException(400, "Başlangıç boyu pozitif olmalı.")
        item.attributes = dict(item.attributes, length_mm=float(length), _length_verified=True)
    
    db.add(item)
    db.flush()
    
    # Create an initial transaction
    tx = StockTransaction(
        stock_item_id=item.id,
        transaction_type=TransactionType.RECEIVE,
        quantity_change=item.quantity,
        quantity_after=item.quantity,
        meta_data=length_snapshot(None, length),
        notes="Initial manual receipt"
    )
    db.add(tx)
    
    db.commit()
    return db.query(StockItem).options(
        joinedload(StockItem.category),
        joinedload(StockItem.lot).joinedload(Lot.material_profile),
        joinedload(StockItem.location)
    ).get(item.id)

# =========================
# ProcessBatch
# =========================

@router.get("/process-batches", response_model=List[ProcessBatchRead])
def list_process_batches(db: Session = Depends(get_db)):
    return db.query(ProcessBatch).all()

@router.post("/process-batches", response_model=ProcessBatchRead, status_code=201)
def create_process_batch(payload: ProcessBatchCreate, db: Session = Depends(get_db)):
    batch = ProcessBatch(
        batch_number=payload.batch_number,
        operation_type=payload.operation_type,
        process_parameters=payload.process_parameters,
        notes=payload.notes,
        status=BatchStatus.PENDING
    )
    
    if payload.stock_item_ids:
        items = db.query(StockItem).filter(StockItem.id.in_(payload.stock_item_ids)).all()
        batch.stock_items = items
        
    db.add(batch)
    db.commit()
    db.refresh(batch)
    return batch

# =========================
# StockTransactions
# =========================

class StockAdjustment(BaseModel):
    expected_quantity: float
    expected_length_mm: Optional[float]
    quantity: float
    length_mm: Optional[float]
    reason: str
    notes: str = ""
    verify_length: bool = False


@router.post("/stock-items/{item_id}/adjust", response_model=StockTransactionRead)
def adjust_stock(item_id: int, payload: StockAdjustment, db: Session = Depends(get_db),
                 user=Depends(require_admin)):
    item = db.query(StockItem).filter(StockItem.id == item_id).with_for_update().first()
    if not item:
        raise HTTPException(404, "Stok bulunamadı.")
    if item.item_type != ItemType.RAW_MATERIAL or (not item.is_active and item.quantity):
        raise HTTPException(400, "Yalnızca hammadde stokları düzeltilebilir.")
    before = stock_length(item.attributes)
    if float(item.quantity) != payload.expected_quantity or (
        float(before) if before is not None else None
    ) != payload.expected_length_mm:
        raise HTTPException(409, "Stok değişti. Listeyi yenileyip tekrar deneyin.")
    qty = measurement(payload.quantity, "Miktar")
    after = measurement(payload.length_mm) if payload.length_mm is not None else before
    if after is not None and bool(qty) != bool(after):
        raise HTTPException(400, "Boy ve miktar birlikte sıfırlanmalı.")
    attrs = dict(item.attributes or {})
    verify = payload.verify_length and after is not None and not attrs.get("_length_verified")
    if not payload.reason.strip() or (item.quantity == qty and before == after and not verify):
        raise HTTPException(400, "Düzeltme nedeni ve değişiklik gerekli.")
    if after is not None and (before != after or verify):
        if before is not None:
            attrs.setdefault("initial_length_mm", float(before))
        item.attributes = dict(attrs, length_mm=float(after), _length_verified=True)
    tx = StockTransaction(
        stock_item_id=item.id, transaction_type=TransactionType.ADJUSTMENT,
        quantity_change=qty-item.quantity, quantity_after=qty, notes=payload.notes.strip(),
        meta_data=dict(**length_snapshot(before, after), reason=payload.reason.strip(),
                       user_id=user.id, username=user.username, quantity_before=float(item.quantity),
                       length_verified=bool(verify)))
    item.quantity = qty
    item.is_active = qty > 0
    db.add(tx)
    db.commit()
    db.refresh(tx)
    return tx


@router.get("/stock-transactions", response_model=List[StockTransactionRead])
def list_stock_transactions(
    stock_item_id: Optional[int] = None,
    db: Session = Depends(get_db)
):
    query = db.query(StockTransaction).options(
        joinedload(StockTransaction.stock_item).joinedload(StockItem.category),
        joinedload(StockTransaction.stock_item).joinedload(StockItem.location),
        joinedload(StockTransaction.stock_item).joinedload(StockItem.lot).joinedload(Lot.material_profile)
    )
    if stock_item_id:
        query = query.filter(StockTransaction.stock_item_id == stock_item_id)
    return query.order_by(StockTransaction.timestamp.desc()).limit(1000).all()

# =========================
# Services (Cut Steel / Complete Batch)
# =========================

@router.post("/cut-steel", response_model=CutSteelResponse)
def api_cut_steel(payload: CutSteelRequest, db: Session = Depends(get_db)):
    return cut_steel_generate_wip(db, payload)

@router.post("/complete-batch", response_model=CompleteBatchResponse)
def api_complete_batch(payload: CompleteBatchRequest, db: Session = Depends(get_db)):
    return complete_process_batch(db, payload)
