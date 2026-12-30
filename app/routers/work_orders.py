# backend/routers/work_orders.py
from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session, joinedload
from sqlalchemy import exists, and_
from pydantic import BaseModel, ConfigDict
from datetime import datetime, timezone, date
from sqlalchemy import asc

from ..database import get_db
from ..models import (
    WorkOrder,
    WorkOrderOperation,
    OrderStatus,
    OperationStatus,
    WorkCenter,
    WorkCenterStatus,
    DieComponent,
    Lot,
    ProductionOrder,
    Die,
    Operator,
    StockItem,
    ItemType,
    Location,
    StockTransaction,
    TransactionType
)


router = APIRouter(prefix="/work-orders", tags=["Work Orders"])


# =====================================
# Pydantic NESTED MODELLER
# =====================================

class FileRead(BaseModel):
    id: int
    original_name: str
    storage_path: str
    mime_type: str
    size_bytes: int
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ComponentTypeNested(BaseModel):
    id: int
    code: str
    name: str
    description: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class StockItemNested(BaseModel):
    id: int
    item_type: Optional[str] = None
    attributes: Optional[dict] = None

    model_config = ConfigDict(from_attributes=True)


class DieComponentNested(BaseModel):
    id: int
    die_id: int
    component_type_id: int
    material_profile_id: Optional[int] = None
    stock_item_id: Optional[int] = None
    package_length_mm: float
    theoretical_consumption_kg: float
    created_at: datetime
    component_type: Optional[ComponentTypeNested] = None
    stock_item: Optional[StockItemNested] = None

    model_config = ConfigDict(from_attributes=True)


class LotNested(BaseModel):
    id: int
    lot_number: Optional[str] = None
    certificate_number: Optional[str] = None
    receive_date: Optional[datetime] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class DieTypeNested(BaseModel):  #NEW
    id: int
    code: str
    name: str
    description: Optional[str] = None
    is_active: bool

    model_config = ConfigDict(from_attributes=True)


class DieNested(BaseModel):
    id: int
    die_number: str
    die_diameter_mm: float
    total_package_length_mm: float
    die_type_id: int
    die_type: Optional[DieTypeNested] = None  # NEW
    die_type_ref: Optional[DieTypeNested] = None
    description: Optional[str] = None
    expected_completion_date: Optional[date] = None
    customer_name: Optional[str] = None
    figure_count: Optional[int] = None
    press_code: Optional[str] = None
    profile_no: Optional[str] = None

    files: List[FileRead] = []

    model_config = ConfigDict(from_attributes=True)


class ProductionOrderNested(BaseModel):
    id: int
    die_id: Optional[int] = None
    order_number: str
    status: OrderStatus
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    die: Optional[DieNested] = None

    model_config = ConfigDict(from_attributes=True)


# =====================================
# WORK ORDER MODELLERİ
# =====================================

class WorkOrderBase(BaseModel):
    production_order_id: Optional[int] = None
    die_component_id: Optional[int] = None
    order_number: Optional[str] = None
    pre_machining_order_number: Optional[str] = None
    stock_item_id: Optional[int] = None
    status: OrderStatus = OrderStatus.Waiting
    theoretical_consumption_kg: float
    actual_consumption_kg: Optional[float] = None
    planned_cut_length_mm: Optional[float] = None
    planned_cut_weight_kg: Optional[float] = None
    lot_id: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class WorkOrderCreate(BaseModel):
    production_order_id: int
    die_component_id: int
    order_number: str
    theoretical_consumption_kg: float
    status: OrderStatus = OrderStatus.Waiting


class WorkOrderUpdate(BaseModel):
    production_order_id: Optional[int] = None
    die_component_id: Optional[int] = None
    order_number: Optional[str] = None
    status: Optional[OrderStatus] = None
    theoretical_consumption_kg: Optional[float] = None
    actual_consumption_kg: Optional[float] = None
    lot_id: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None


class WorkOrderRead(WorkOrderBase):
    id: int
    created_at: datetime
    die_component: Optional[DieComponentNested] = None
    lot: Optional[LotNested] = None
    production_order: Optional[ProductionOrderNested] = None
    stock_item: Optional[StockItemNested] = None

    model_config = ConfigDict(from_attributes=True)


# =====================================
# WORK CENTER / OPERATION NESTED MODELLER
# =====================================

class WorkCenterNested(BaseModel):
    id: int
    name: str
    status: WorkCenterStatus
    location: Optional[str] = None
    capacity_per_hour: Optional[int] = None
    setup_time_minutes: Optional[int] = None
    cost_per_hour: Optional[float] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class OperationTypeNested(BaseModel):
    id: int
    code: str
    name: str
    description: Optional[str] = None
    is_active: bool = True
    is_cutting: bool = False

    model_config = ConfigDict(from_attributes=True)


class WorkOrderNestedForOperation(BaseModel):
    id: int
    production_order_id: Optional[int] = None
    die_component_id: Optional[int] = None
    order_number: Optional[str] = None
    pre_machining_order_number: Optional[str] = None
    status: OrderStatus
    theoretical_consumption_kg: float
    actual_consumption_kg: Optional[float] = None
    planned_cut_length_mm: Optional[float] = None
    planned_cut_weight_kg: Optional[float] = None
    lot_id: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    created_at: datetime
    die_component: Optional[DieComponentNested] = None
    production_order: Optional[ProductionOrderNested] = None
    stock_item: Optional[StockItemNested] = None

    model_config = ConfigDict(from_attributes=True)


class WorkOrderOperationBase(BaseModel):
    work_order_id: int
    sequence_number: int
    operation_name: str
    work_center_id: Optional[int]
    operator_name: Optional[str] = None
    status: OperationStatus = OperationStatus.Waiting
    estimated_duration_minutes: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    notes: Optional[str] = None


class WorkOrderOperationCreate(BaseModel):
    work_order_id: int
    sequence_number: int
    operation_type_id: int
    operation_name: Optional[str] = None
    work_center_id: Optional[int] = None
    estimated_duration_minutes: Optional[int] = None
    notes: Optional[str] = None
    status: OperationStatus = OperationStatus.Waiting

class WorkOrderOperationUpdate(BaseModel):
    sequence_number: Optional[int] = None
    operation_type_id: Optional[int] = None
    operation_name: Optional[str] = None
    work_center_id: Optional[int] = None
    operator_name: Optional[str] = None
    status: Optional[OperationStatus] = None
    estimated_duration_minutes: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    notes: Optional[str] = None

class WorkOrderOperationRead(BaseModel):
    id: int
    work_order_id: int
    sequence_number: int
    operation_type_id: int
    operation_name: Optional[str] = None
    work_center_id: Optional[int] = None   # nullable
    operator_name: Optional[str] = None
    status: OperationStatus
    estimated_duration_minutes: Optional[int] = None
    started_at: Optional[datetime] = None
    completed_at: Optional[datetime] = None
    notes: Optional[str] = None
    created_at: datetime

    work_center: Optional[WorkCenterNested] = None
    operation_type: Optional[OperationTypeNested] = None
    work_order: Optional[WorkOrderNestedForOperation] = None

    model_config = ConfigDict(from_attributes=True)


class WorkOrderOperationWithWorkOrderRead(WorkOrderOperationRead):
    work_order: Optional[WorkOrderNestedForOperation] = None

class AssignOperationRequest(BaseModel):
    work_center_id: int
    operator_name: Optional[str] = None

class LotForSawRead(BaseModel):
    id: int
    certificate_number: Optional[str] = None
    supplier: Optional[str] = None
    length_mm: Optional[float] = None
    gross_weight_kg: Optional[float] = None
    remaining_kg: float
    received_date: Optional[datetime] = None
    stock_item_id: int
    alloy: Optional[str] = None
    diameter_mm: Optional[int] = None
    material_profile: Optional[dict] = None

    model_config = ConfigDict(from_attributes=True)

# =====================================
# WORK ORDER ENDPOINT'LERİ
# =====================================

@router.get("/", response_model=List[WorkOrderRead])
# def list_work_orders(db: Session = Depends(get_db)):
#     rows = (
def list_work_orders(
    skip: int = 0,
    limit: int = 20,
    status: Optional[OrderStatus] = None,
    search: Optional[str] = None,
    db: Session = Depends(get_db),
):
    q = (
        db.query(WorkOrder)
        .options(
            joinedload(WorkOrder.die_component).joinedload(DieComponent.component_type),
            joinedload(WorkOrder.die_component).joinedload(DieComponent.stock_item),
            joinedload(WorkOrder.stock_item),
            joinedload(WorkOrder.lot),
            joinedload(WorkOrder.production_order).joinedload(ProductionOrder.die).options(
                joinedload(Die.die_type),
                joinedload(Die.files),
            ),
        )
        .order_by(WorkOrder.created_at.desc())
        )

    if status:
        q = q.filter(WorkOrder.status == status)

    if search:
        term = f"%{search.lower()}%"
        from sqlalchemy import or_, func as sqlfunc
        q = q.join(WorkOrder.production_order).join(ProductionOrder.die).join(
            WorkOrder.die_component
        ).join(DieComponent.component_type).filter(
            or_(
                sqlfunc.lower(WorkOrder.order_number).like(term),
                sqlfunc.lower(Die.die_number).like(term),
            )
        )

    rows = q.offset(skip).limit(limit).all()
    #     .all()
    # )
    return rows


# @router.get("/{id}", response_model=WorkOrderRead)
@router.get("/{id}", response_model=WorkOrderRead)
def get_work_order(id: int, db: Session = Depends(get_db)):
    wo = (
        db.query(WorkOrder)
        .options(
            joinedload(WorkOrder.die_component).joinedload(DieComponent.component_type),
            joinedload(WorkOrder.die_component).joinedload(DieComponent.stock_item),
            joinedload(WorkOrder.lot),
            joinedload(WorkOrder.stock_item),
            joinedload(WorkOrder.production_order).joinedload(ProductionOrder.die).options(                         # ✅ EKLE
                joinedload(Die.die_type),
                joinedload(Die.files),
            ),
        )
        .filter(WorkOrder.id == id)
        .first()
    )
    if not wo:
        raise HTTPException(status_code=404, detail="Work order not found")
    return wo


# @router.post("/", response_model=WorkOrderRead, status_code=201)
@router.post("/", response_model=WorkOrderRead, status_code=201)
def create_work_order(payload: WorkOrderCreate, db: Session = Depends(get_db)):
    existing = (
        db.query(WorkOrder)
        .filter(WorkOrder.order_number == payload.order_number)
        .first()
    )
    if existing:
        raise HTTPException(status_code=400, detail="Work order number already exists")

    wo = WorkOrder(
        production_order_id=payload.production_order_id,
        die_component_id=payload.die_component_id,
        order_number=payload.order_number,
        theoretical_consumption_kg=payload.theoretical_consumption_kg,
        status=payload.status,
    )
    db.add(wo)
    db.commit()
    db.refresh(wo)

    # nestedleri load edelim
    wo = (
        db.query(WorkOrder)
        .options(
            joinedload(WorkOrder.die_component).joinedload(DieComponent.component_type),
            joinedload(WorkOrder.die_component).joinedload(DieComponent.stock_item),
            joinedload(WorkOrder.lot).joinedload(Lot.stock_item),
            joinedload(WorkOrder.production_order).joinedload(ProductionOrder.die),
        )
        .get(wo.id)
    )
    return wo


# @router.patch("/{id}", response_model=WorkOrderRead)
@router.patch("/{id}", response_model=WorkOrderRead)
def update_work_order(id: int, payload: WorkOrderUpdate, db: Session = Depends(get_db)):
    wo = db.query(WorkOrder).get(id)
    if not wo:
        raise HTTPException(status_code=404, detail="Work order not found")

    for field, value in payload.model_dump(exclude_unset=True).items():
        setattr(wo, field, value)

    db.commit()
    db.refresh(wo)
    wo = (
        db.query(WorkOrder)
        .options(
            joinedload(WorkOrder.die_component)
            .joinedload(DieComponent.component_type),
            joinedload(WorkOrder.die_component)
            .joinedload(DieComponent.stock_item),
            joinedload(WorkOrder.lot)
            .joinedload(Lot.stock_item),
            joinedload(WorkOrder.production_order)
            .joinedload(ProductionOrder.die),
        )
        .get(wo.id)
    )
    return wo


# =====================================
# WORK ORDER OPERATIONS ENDPOINT'LERİ
# =====================================

# Aynı app içinde ama farklı prefix kullanmak için ikinci router'ı da buradan expose edeceğiz.
ops_router = APIRouter(prefix="/work-order-operations", tags=["Work Order Operations"])

# =====================================
# HELPER: otomatik work-order tamamlama
# =====================================

def _auto_complete_work_order(db: Session, work_order_id: int) -> None:
    """
    Bir work order'a ait TÜM operasyonlar Completed durumuna gelince
    work order'ın kendisini de otomatik olarak Completed yapar.
    """
    wo = db.query(WorkOrder).get(work_order_id)
    if not wo or wo.status == OrderStatus.Completed:
        return

    all_ops = (
        db.query(WorkOrderOperation)
        .filter(WorkOrderOperation.work_order_id == work_order_id)
        .all()
    )

    if all_ops and all(op.status == OperationStatus.Completed for op in all_ops):
        wo.status = OrderStatus.Completed
        wo.completed_at = datetime.now(timezone.utc)


def _auto_start_work_order(db: Session, work_order_id: int) -> None:
    """
    Bir operasyon InProgress'e geçince, iş emri hâlâ Waiting ise
    otomatik olarak InProgress'e alır ve started_at'i damgalar.
    """
    wo = db.query(WorkOrder).get(work_order_id)
    if not wo or wo.status != OrderStatus.Waiting:
        return
    wo.status = OrderStatus.InProgress
    wo.started_at = datetime.now(timezone.utc)


class StartOperationRequest(BaseModel):
    work_center_id: int
    operator_name: Optional[str] = None # name değil sicil no yapalım
    notes: Optional[str] = None


@ops_router.get("/by-work-order/{work_order_id}", response_model=List[WorkOrderOperationRead])
def list_operations_for_work_order(
    work_order_id: int,
    db: Session = Depends(get_db),
):
    rows = (
        db.query(WorkOrderOperation)
        .options(joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.operation_type),)
        .filter(WorkOrderOperation.work_order_id == work_order_id)
        .order_by(WorkOrderOperation.sequence_number.asc())
        .all()
    )
    return rows


# ---------------------------
# ASSIGNED QUEUE (work_center_id = X)
# ---------------------------
@ops_router.get("/assigned/by-work-center/{work_center_id}", response_model=List[WorkOrderOperationWithWorkOrderRead])
def list_assigned_operations_by_work_center(work_center_id: int, db: Session = Depends(get_db)):
    rows = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.operation_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.die_component)
                .joinedload(DieComponent.component_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.production_order)
                .joinedload(ProductionOrder.die)
                .joinedload(Die.die_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.production_order)
                .joinedload(ProductionOrder.die)
                .joinedload(Die.files),
            joinedload(WorkOrderOperation.work_order).joinedload(WorkOrder.stock_item)
        )
        .filter(WorkOrderOperation.work_center_id == work_center_id,
        WorkOrderOperation.status.in_([OperationStatus.Waiting, OperationStatus.InProgress, OperationStatus.Paused]),)
        .order_by(WorkOrderOperation.created_at.asc())
        .all()
    )
    return rows


# ---------------------------
# ELIGIBLE QUEUE (work_center_id IS NULL + wc.operation_types includes op.operation_type_id)
# ---------------------------
@ops_router.get("/eligible/by-work-center/{work_center_id}", response_model=List[WorkOrderOperationWithWorkOrderRead])
def list_eligible_operations_for_work_center(work_center_id: int, db: Session = Depends(get_db)):
    wc = (
        db.query(WorkCenter)
        .options(joinedload(WorkCenter.operation_types))
        .get(work_center_id)
    )
    if not wc:
        raise HTTPException(status_code=404, detail="Work center not found")

    op_type_ids = [ot.id for ot in wc.operation_types]
    if not op_type_ids:
        return []

    rows = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.operation_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.die_component)
                .joinedload(DieComponent.component_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.production_order)
                .joinedload(ProductionOrder.die)
                .joinedload(Die.die_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.production_order)
                .joinedload(ProductionOrder.die)
                .joinedload(Die.files),
            joinedload(WorkOrderOperation.work_order).joinedload(WorkOrder.stock_item)
        )
        .filter(
            WorkOrderOperation.work_center_id.is_(None),
            WorkOrderOperation.operation_type_id.in_(op_type_ids),
            WorkOrderOperation.status == OperationStatus.Waiting,
        )
        .order_by(WorkOrderOperation.created_at.asc())
        .all()
    )
    return rows


# ---------------------------
# ASSIGN (eligible -> assigned)
# ---------------------------
# Operatör panelinde “uygun iş listesinden seçip merkezi seçip başlat” akışı var — bu endpoint operatör panelinde kullanılacak.
@ops_router.post("/{id}/assign", response_model=WorkOrderOperationRead)
def assign_operation(id: int, payload: AssignOperationRequest, db: Session = Depends(get_db)):
    op_row = db.query(WorkOrderOperation).get(id)
    if not op_row:
        raise HTTPException(status_code=404, detail="Work order operation not found")

    if op_row.work_center_id is not None:
        raise HTTPException(status_code=400, detail="Operation is already assigned to a work center")

    if op_row.status != OperationStatus.Waiting:
        raise HTTPException(status_code=400, detail="Only Waiting operations can be assigned")

    wc = (
        db.query(WorkCenter)
        .options(joinedload(WorkCenter.operation_types))
        .get(payload.work_center_id)
    )
    if not wc:
        raise HTTPException(status_code=404, detail="Work center not found")

    allowed_ids = {ot.id for ot in wc.operation_types}
    if op_row.operation_type_id not in allowed_ids:
        raise HTTPException(status_code=400, detail="This work center cannot perform this operation type")

    op_row.work_center_id = wc.id
    if payload.operator_name:
        op_row.operator_name = payload.operator_name

    db.commit()
    db.refresh(op_row)

    op_row = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.operation_type),
        )
        .get(op_row.id)
    )
    return op_row


@ops_router.get("/by-work-center/{work_center_id}", response_model=List[WorkOrderOperationWithWorkOrderRead])
def list_operations_by_work_center(
    work_center_id: int,
    db: Session = Depends(get_db),
):
    rows = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.operation_type),
            joinedload(WorkOrderOperation.work_order).joinedload(WorkOrder.die_component).joinedload(DieComponent.component_type),
            joinedload(WorkOrderOperation.work_order).joinedload(WorkOrder.production_order).joinedload(ProductionOrder.die),
            joinedload(WorkOrderOperation.work_order).joinedload(WorkOrder.production_order).joinedload(ProductionOrder.die).joinedload(Die.die_type),
            joinedload(WorkOrderOperation.work_order).joinedload(WorkOrder.production_order).joinedload(ProductionOrder.die).joinedload(Die.files),
            joinedload(WorkOrderOperation.work_order).joinedload(WorkOrder.stock_item),
        )
        .filter(WorkOrderOperation.work_center_id == work_center_id,
        WorkOrderOperation.status.in_([OperationStatus.Waiting, OperationStatus.InProgress, OperationStatus.Paused]),)
        .order_by(WorkOrderOperation.created_at.asc())
        .all()
    )
    return rows


# @ops_router.post("/", response_model=WorkOrderOperationRead, status_code=201)
@ops_router.post("/", response_model=WorkOrderOperationRead, status_code=201)
def create_work_order_operation(
    payload: WorkOrderOperationCreate,
    db: Session = Depends(get_db),
):
    op_row = WorkOrderOperation(**payload.model_dump())
    db.add(op_row)
    db.commit()
    db.refresh(op_row)

    op_row = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.operation_type),
        )
        .get(op_row.id)
    )
    return op_row


@ops_router.patch("/{id}", response_model=WorkOrderOperationRead)
def update_work_order_operation(
    id: int,
    payload: WorkOrderOperationUpdate,
    db: Session = Depends(get_db),
):
    op = db.query(WorkOrderOperation).get(id)
    if not op:
        raise HTTPException(status_code=404, detail="Work order operation not found")

    data = payload.model_dump(exclude_unset=True)

    # Eğer status güncellenecekse özel mantığı burada çalıştır
    if "status" in data:
        new_status = data["status"]

        # new_status hem Enum hem string gelebilir, normalize edelim
        if isinstance(new_status, str):
            new_status = OperationStatus(new_status)

        def require_work_center(): # operatör starı start_ope ile yapacak buradaki admin yapmak isterse diye
            if op.work_center_id is None:
                raise HTTPException(
                    status_code=400,
                    detail="Bu işlem için önce work center atanmış olmalı.",
                )

        # ---- InProgress'e geçerken: önceki operasyonlar tamam mı? ----
        if new_status == OperationStatus.InProgress:
            require_work_center()
            previous_ops = (
                db.query(WorkOrderOperation)
                .filter(
                    WorkOrderOperation.work_order_id == op.work_order_id,
                    WorkOrderOperation.sequence_number < op.sequence_number,
                )
                .all()
            )
            if any(p.status != OperationStatus.Completed for p in previous_ops):
                raise HTTPException(
                    status_code=400,
                    detail="Önceki operasyon(lar) tamamlanmadan bu operasyon başlatılamaz.",
                )

            op.status = OperationStatus.InProgress
            op.started_at = datetime.now(timezone.utc)

            # İş emri hâlâ Waiting ise InProgress'e al
            _auto_start_work_order(db, op.work_order_id)

            # Work center'ı meşgul yap
            wc = db.query(WorkCenter).get(op.work_center_id)
            # if wc:
            #     wc.status = WorkCenterStatus.Busy
            if wc:
                is_isil_islem = False
                if op.operation_type and op.operation_type.name in ['ISIL İŞLEM TARTIM', 'ISIL İŞLEM']:
                    is_isil_islem = True
                elif wc.name in ['ISIL İŞLEM TARTIM', 'ISIL İŞLEM']:
                    is_isil_islem = True
                
                if not is_isil_islem:
                    wc.status = WorkCenterStatus.Busy

        elif new_status == OperationStatus.Paused:
            require_work_center()
            op.status = OperationStatus.Paused
            wc = db.query(WorkCenter).get(op.work_center_id)
            if wc:
                wc.status = WorkCenterStatus.Available
            # log eklenecek

        elif new_status == OperationStatus.Cancelled:
            require_work_center()
            op.status = OperationStatus.Cancelled
            op.completed_at = datetime.now(timezone.utc)

            wc = db.query(WorkCenter).get(op.work_center_id)
            if wc:
                wc.status = WorkCenterStatus.Available

            # log eklenecek

        # ---- Completed'a geçerken: bitiş tarihi ve work center durumu ----
        elif new_status == OperationStatus.Completed:
            require_work_center()
            op.status = OperationStatus.Completed
            op.completed_at = datetime.now(timezone.utc)

            wc = db.query(WorkCenter).get(op.work_center_id)
            if wc:
                wc.status = WorkCenterStatus.Available

            # Tüm operasyonlar bittiyse work order'ı da tamamla
            _auto_complete_work_order(db, op.work_order_id)

        else:
            # Diğer statüler için sadece doğrudan ata
            op.status = new_status

        # Generic loop'ta bir daha status set etmeyelim
        data.pop("status", None)
        

    # status dışındaki alanları generic olarak güncelle
    for field, value in data.items():
        setattr(op, field, value)

    db.commit()
    db.refresh(op)
    op = (
        db.query(WorkOrderOperation)
        .options(joinedload(WorkOrderOperation.work_center))
        .get(op.id)
    )
    return op


@ops_router.post("/{id}/start", response_model=WorkOrderOperationRead)
def start_operation(
    id: int,
    payload: StartOperationRequest,
    db: Session = Depends(get_db),
):
    """
    Eğer operasyon zaten assigned değilse → seçilen work_center’a assign eder
    Zaten başka merkeze assigned ise → 400
    Status Waiting veya Paused ise başlatır
    Önceki operasyonlar tamam mı kontrol eder
    started_at set eder
    WorkCenter → Busy yapar
    """
    op_row = (
        db.query(WorkOrderOperation)
        .options(joinedload(WorkOrderOperation.work_center),
                 joinedload(WorkOrderOperation.operation_type))
        .get(id)
    )
    if not op_row:
        raise HTTPException(status_code=404, detail="Work order operation not found")

    # sadece Waiting / Paused başlatılabilir
    if op_row.status not in (OperationStatus.Waiting, OperationStatus.Paused):
        raise HTTPException(status_code=400, detail="Only Waiting/Paused operations can be started")

    # work center ataması: yoksa ata, varsa aynı mı kontrol et
    if op_row.work_center_id is None:
        wc = (
            db.query(WorkCenter)
            .options(joinedload(WorkCenter.operation_types))
            .get(payload.work_center_id)
        )
        if not wc:
            raise HTTPException(status_code=404, detail="Work center not found")

        allowed_ids = {ot.id for ot in wc.operation_types}
        if op_row.operation_type_id not in allowed_ids:
            raise HTTPException(status_code=400, detail="This work center cannot perform this operation type")

        op_row.work_center_id = wc.id

    else:
        # zaten assigned ise farklı bir wc ile start edilemesin
        if op_row.work_center_id != payload.work_center_id:
            raise HTTPException(status_code=400, detail="Operation is already assigned to another work center")

        wc = db.query(WorkCenter).get(op_row.work_center_id)
        if not wc:
            raise HTTPException(status_code=404, detail="Assigned work center not found")

    # önceki operasyonlar tamam mı?
    previous_ops = (
        db.query(WorkOrderOperation)
        .filter(
            WorkOrderOperation.work_order_id == op_row.work_order_id,
            WorkOrderOperation.sequence_number < op_row.sequence_number,
        )
        .all()
    )
    not_completed = [p for p in previous_ops if p.status != OperationStatus.Completed]
    if not_completed:
        raise HTTPException(
            status_code=400,
            detail="Önceki operasyon(lar) tamamlanmadan bu operasyon başlatılamaz.",
        )

    # başlat
    op_row.status = OperationStatus.InProgress
    op_row.started_at = datetime.now(timezone.utc)

    # İş emri hâlâ Waiting ise InProgress'e al
    _auto_start_work_order(db, op_row.work_order_id)

    # Move WIP stock item to WorkCenter's location
    work_order = db.query(WorkOrder).get(op_row.work_order_id)
    if work_order and work_order.stock_item_id:
        wc_location = db.query(Location).filter(Location.work_center_id == wc.id).first()
        if wc_location:
            wip_item = db.query(StockItem).get(work_order.stock_item_id)
            if wip_item and wip_item.location_id != wc_location.id:
                wip_item.location_id = wc_location.id
                txn = StockTransaction(
                    stock_item_id=wip_item.id,
                    transaction_type=TransactionType.LOCATION_MOVE,
                    quantity_change=0,
                    quantity_after=wip_item.quantity,
                    notes=f"Moved to work center {wc.name}",
                    work_order_id=op_row.work_order_id
                )
                db.add(txn)

    if payload.operator_name:
        op_row.operator_name = payload.operator_name

    # work center busy
    # wc.status = WorkCenterStatus.Busy
    is_isil_islem = False
    if op_row.operation_type and op_row.operation_type.name in ['ISIL İŞLEM TARTIM', 'ISIL İŞLEM']:
        is_isil_islem = True
    elif wc.name in ['ISIL İŞLEM TARTIM', 'ISIL İŞLEM']:
        is_isil_islem = True
        
    if not is_isil_islem:
        wc.status = WorkCenterStatus.Busy

    db.commit()
    db.refresh(op_row)

    op_row = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.operation_type),
        )
        .get(op_row.id)
    )
    return op_row


class AvailableForOperatorRequest(BaseModel):
    operator_id: int
    operation_type_id: int


# Seçilen operation type + önceki işlemler tamam
# Operator’un izinli work center’ları içinden, seçilen operation_type_id için, başlatılabilir operasyonlar listesi
@ops_router.post("/available-for-operator", response_model=List[WorkOrderOperationWithWorkOrderRead])
def available_for_operator(payload: AvailableForOperatorRequest, db: Session = Depends(get_db)):
    # operator + work centers + their op types
    op = (
        db.query(Operator)
        .options(joinedload(Operator.work_centers).joinedload(WorkCenter.operation_types))
        .get(payload.operator_id)
    )
    if not op:
        raise HTTPException(status_code=404, detail="Operator not found")

    allowed_wc_ids = [wc.id for wc in op.work_centers]
    if not allowed_wc_ids:
        return []

    # operatorın izinli WC’leri içinde bu operation type’ı yapabilen WC var mı?
    eligible_wc_ids = []
    for wc in op.work_centers:
        if any(ot.id == payload.operation_type_id for ot in wc.operation_types):
            eligible_wc_ids.append(wc.id)

    if not eligible_wc_ids:
        return []

    # previous ops completed check: NOT EXISTS (previous not completed)
    prev_not_completed = exists().where(and_(
        WorkOrderOperation.work_order_id == WorkOrderOperation.work_order_id,  # placeholder; aşağıda correlate edeceğiz
    ))

    # SQLAlchemy correlate için doğru kullanım:
    prev_not_completed = (
        db.query(WorkOrderOperation.id)
        .filter(
            WorkOrderOperation.work_order_id == WorkOrderOperation.work_order_id,  # correlate
        )
    )

    # Daha net yazalım: alias ile
    from sqlalchemy.orm import aliased
    Prev = aliased(WorkOrderOperation)

    rows = (
        db.query(WorkOrderOperation)  
        .options(
            joinedload(WorkOrderOperation.operation_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.die_component)
                .joinedload(DieComponent.component_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.production_order)
                .joinedload(ProductionOrder.die)
                .joinedload(Die.die_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.production_order)
                .joinedload(ProductionOrder.die)
                .joinedload(Die.files),
            joinedload(WorkOrderOperation.work_order).joinedload(WorkOrder.stock_item)
        )
        .filter(
            WorkOrderOperation.status == OperationStatus.Waiting,
            WorkOrderOperation.work_center_id.is_(None),
            WorkOrderOperation.operation_type_id == payload.operation_type_id,
            ~exists().where(and_(
                Prev.work_order_id == WorkOrderOperation.work_order_id,
                Prev.sequence_number < WorkOrderOperation.sequence_number,
                Prev.status != OperationStatus.Completed,
            ))
        )
        .order_by(WorkOrderOperation.created_at.asc())
        .all()
    )
    return rows


@ops_router.get("/{operation_id}/available-lots", response_model=List[LotForSawRead])
def list_available_lots_for_operation(operation_id: int, db: Session = Depends(get_db)):
    op = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.die_component)
                .joinedload(DieComponent.stock_item),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.stock_item)
        )
        .get(operation_id)
    )
    if not op or not op.work_order:
        return []

    component_stock = None
    if op.work_order.pre_machining_order_number and op.work_order.stock_item:
        component_stock = op.work_order.stock_item
    elif op.work_order.die_component and op.work_order.die_component.stock_item:
        component_stock = op.work_order.die_component.stock_item

    items_query = db.query(StockItem).options(
        joinedload(StockItem.lot).joinedload(Lot.supplier),
        joinedload(StockItem.lot).joinedload(Lot.material_profile)
    )

    if component_stock:
        # A specific stock item was chosen, only return this one
        items_query = items_query.filter(
            StockItem.id == component_stock.id,
            StockItem.is_active == True,
            StockItem.quantity > 0
        )
    elif op.work_order.die_component and op.work_order.die_component.material_profile_id:
        # Only a material profile was chosen, return all RAW_MATERIALs for this profile
        req_profile_id = op.work_order.die_component.material_profile_id
        items_query = items_query.filter(
            StockItem.item_type == ItemType.RAW_MATERIAL,
            StockItem.is_active == True,
            StockItem.quantity > 0
        ).join(StockItem.lot).filter(Lot.material_profile_id == req_profile_id)
    else:
        return []

    items = items_query.all()

    out = []
    for item in items:
        dia = None
        alloy = None
        if item.lot and item.lot.material_profile:
             dia = item.lot.material_profile.attributes.get("diameter_mm")
             alloy = item.lot.material_profile.attributes.get("alloy")
        elif item.attributes:
             dia = item.attributes.get("diameter_mm")
             alloy = item.attributes.get("alloy")

        lot = item.lot
        out.append(LotForSawRead(
            id=item.id,
            stock_item_id=item.id,
            certificate_number=lot.certificate_number if lot else None,
            supplier=lot.supplier.name if lot and lot.supplier else None,
            length_mm=item.attributes.get("length_mm") if item.attributes else None,
            gross_weight_kg=float(item.quantity),
            remaining_kg=float(item.quantity),
            received_date=lot.receive_date if lot else item.created_at,
            alloy=alloy,
            diameter_mm=dia,
            material_profile={"display_name": lot.material_profile.display_name} if lot and lot.material_profile else None,
        ))
    return out

class CompleteSawRequest(BaseModel):
    lot_id: int
    length_mm: float
    kerf_mm: float = 0
    quantity_kg: float
    note: Optional[str] = None

@ops_router.post("/{operation_id}/complete-saw", response_model=WorkOrderOperationRead)
def complete_saw_operation(operation_id: int, payload: CompleteSawRequest, db: Session = Depends(get_db)):
    op = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.die_component)
                .joinedload(DieComponent.stock_item),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.stock_item),
            joinedload(WorkOrderOperation.operation_type),
        )
        .filter(WorkOrderOperation.id == operation_id)
        .with_for_update(of=WorkOrderOperation)
        .first()
    )

    if not op:
        raise HTTPException(status_code=404, detail="Work order operation not found")

    if op.work_center_id is None:
        raise HTTPException(status_code=400, detail="Work center must be assigned before completing")

    if op.status in (OperationStatus.Completed, OperationStatus.Cancelled):
        raise HTTPException(status_code=400, detail="Operation is already completed/cancelled")

    if op.operation_type.code not in ["T", "SAW", "TESTERE"]:
        raise HTTPException(status_code=400, detail=f"This endpoint is only for SAW/TESTERE operations (got {op.operation_type.code})")

    if payload.quantity_kg <= 0:
        raise HTTPException(status_code=400, detail="quantity_kg must be > 0")

    wo = op.work_order
    if not wo:
        raise HTTPException(status_code=400, detail="Work order not found")
        
    if not wo.die_component and not wo.pre_machining_order_number:
        raise HTTPException(status_code=400, detail="Work order must have a die component or be a pre-machining order")

    # Use the inventory service to cut steel and generate WIP
    from ..services.inventory_service import cut_steel_generate_wip
    from ..schemas.inventory import CutSteelRequest

    child_attrs = {}
    if wo.die_component and wo.die_component.stock_item:
        child_attrs = wo.die_component.stock_item.attributes or {}
    elif wo.pre_machining_order_number and wo.stock_item:
        child_attrs = wo.stock_item.attributes or {}
        
    child_attrs = dict(child_attrs, length_mm=payload.length_mm)
    for key in ("initial_length_mm", "boy_mm", "boy", "length"):
        child_attrs.pop(key, None)
        
    import decimal
    for k, v in child_attrs.items():
        if isinstance(v, decimal.Decimal):
            child_attrs[k] = float(v)

    if wo.pre_machining_order_number:
        child_attrs["Sipariş Türü"] = "Ön İşleme"
    elif wo.production_order and wo.production_order.die:
        child_attrs["Kalıp"] = wo.production_order.die.die_number
        if wo.die_component and wo.die_component.component_type:
            child_attrs["Bileşen"] = wo.die_component.component_type.name

    cut_req = CutSteelRequest(
        parent_stock_item_id=payload.lot_id,  # payload.lot_id holds the selected StockItem.id from available-lots
        cut_quantity=payload.quantity_kg,
        kerf_mm=payload.kerf_mm,
        child_attributes=child_attrs,
        work_order_id=wo.id,
        notes=payload.note
    )
    
    try:
        res = cut_steel_generate_wip(db, cut_req, commit=False)
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))

    wo.actual_cut_length_mm = payload.length_mm
    wo.actual_cut_weight_kg = payload.quantity_kg
    # Set WorkOrder properties
    wo.actual_consumption_kg = (float(wo.actual_consumption_kg) if wo.actual_consumption_kg else 0) + payload.quantity_kg
    if res.parent.lot_id:
        wo.lot_id = res.parent.lot_id

    # Complete operation
    op.status = OperationStatus.Completed
    op.completed_at = datetime.now(timezone.utc)

    wc = db.query(WorkCenter).get(op.work_center_id)
    if wc:
        wc.status = WorkCenterStatus.Available

    _auto_complete_work_order(db, op.work_order_id)

    db.commit()
    db.refresh(op)

    op = (
        db.query(WorkOrderOperation)
        .options(
            joinedload(WorkOrderOperation.work_center),
            joinedload(WorkOrderOperation.operation_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.die_component)
                .joinedload(DieComponent.component_type),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.production_order)
                .joinedload(ProductionOrder.die),
            joinedload(WorkOrderOperation.work_order)
                .joinedload(WorkOrder.production_order)
                .joinedload(ProductionOrder.die)
                .joinedload(Die.files),
        )
        .get(op.id)
    )
    return op
