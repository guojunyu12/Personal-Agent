"""Authenticated P0-3 nutrition APIs."""
from __future__ import annotations
from datetime import date
from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, Response, UploadFile, status
import hashlib
from sqlalchemy.exc import IntegrityError
from app.auth import require_user
from app.data_access import NotFound, user_scope
from app.models import ApiResponse
from . import nutrition_service as service
from . import food_image_service
from .nutrition_schemas import NutritionTargetCreate, NutritionTargetPatch, NutritionTargetCalculate, MealPlanCreate, MealPlanGenerateRequest, MealReplaceRequest, MealLogCreate
from .nutrition_schemas import FoodImageReferenceCreate, FoodRecognitionRequest, FoodRecognitionConfirm
router=APIRouter(prefix="/api/fitness",tags=["fitness-nutrition"])
def run(uid,fn,*args,**kwargs):
 with user_scope(uid): return fn(*args,**kwargs)
def nf(): return HTTPException(404,detail={"code":"not_found","message":"没有找到这条饮食记录"})
def conflict(msg): return HTTPException(409,detail={"code":"conflict","message":msg})
@router.get("/nutrition/targets")
def targets(uid:str=Depends(require_user)): return ApiResponse(status="nutrition_targets",data={"targets":run(uid,service.list_targets,uid)})
@router.get("/nutrition/targets/history")
def target_history(uid:str=Depends(require_user)):
 targets = run(uid, service.list_targets, uid)
 return ApiResponse(status="nutrition_target_history", data={"targets": targets, "history": targets})
@router.get("/nutrition/targets/current")
def current_target(uid:str=Depends(require_user)):
 targets = run(uid, service.list_targets, uid)
 current = next((item for item in targets if item.get("status") == "active"), None)
 if current is None:
  raise nf()
 return ApiResponse(status="nutrition_target", data={"target": current})
@router.get("/nutrition/targets/{target_id}")
def target_detail(target_id:int,uid:str=Depends(require_user)):
 try: return ApiResponse(status="nutrition_target",data={"target":run(uid,service.get_target,uid,target_id)})
 except NotFound as e: raise nf() from e
@router.post("/nutrition/targets",status_code=201)
def create_target(body:NutritionTargetCreate,response:Response,uid:str=Depends(require_user)):
 try:r,created=run(uid,service.create_target,uid,body)
 except (ValueError,IntegrityError) as e: raise HTTPException(422 if isinstance(e,ValueError) else 409,str(e)) from e
 if not created:response.status_code=200
 return ApiResponse(status="nutrition_target",data={"target":r,"idempotent_replay":not created})
@router.post("/nutrition/targets/calculate")
def calculate_target(body:NutritionTargetCalculate,response:Response,uid:str=Depends(require_user)):
 try:r,created=run(uid,service.calculate_target,uid,body)
 except ValueError as e: raise HTTPException(422,str(e)) from e
 if not created: response.status_code=200
 return ApiResponse(status="nutrition_target",data={"target":r,"idempotent_replay":not created})
@router.patch("/nutrition/targets/{target_id}")
def update_target(target_id:int,body:NutritionTargetPatch,uid:str=Depends(require_user)):
 try:r=run(uid,service.update_target,uid,target_id,body)
 except NotFound as e:raise nf() from e
 except ValueError as e:raise HTTPException(422,str(e)) from e
 return ApiResponse(status="nutrition_target",data={"target":r})
@router.get("/ingredients")
def ingredients(q:str|None=Query(None,max_length=128),category:str|None=Query(None,max_length=64),allergen:str|None=Query(None,max_length=64),uid:str=Depends(require_user)):
 return ApiResponse(status="ingredients",data={"ingredients":run(uid,service.list_ingredients,q,category,allergen)})
@router.get("/ingredients/{ingredient_id}")
def ingredient_detail(ingredient_id:int,uid:str=Depends(require_user)):
 try:r=run(uid,service.get_ingredient,ingredient_id)
 except NotFound as e:raise nf() from e
 return ApiResponse(status="ingredient",data={"ingredient":r})

@router.get("/nutrition/ingredients")
def nutrition_ingredients(q:str|None=Query(None,max_length=128),category:str|None=Query(None,max_length=64),allergen:str|None=Query(None,max_length=64),uid:str=Depends(require_user)):
 return ingredients(q,category,allergen,uid)
@router.get("/nutrition/ingredients/{ingredient_id}")
def nutrition_ingredient_detail(ingredient_id:int,uid:str=Depends(require_user)):
 return ingredient_detail(ingredient_id,uid)
@router.post("/meal-plans/generate")
def generate_plan(body:MealPlanGenerateRequest,uid:str=Depends(require_user)):
 try:r=run(uid,service.generate_plan,uid,body)
 except ValueError as e:raise HTTPException(422,str(e)) from e
 return ApiResponse(status="meal_plan_draft",data={"draft":r})
@router.post("/meal-plans",status_code=201)
def create_plan(body:MealPlanCreate,response:Response,uid:str=Depends(require_user)):
 try:r,created=run(uid,service.create_plan,uid,body)
 except NotFound as e:raise nf() from e
 except ValueError as e:raise HTTPException(422,str(e)) from e
 except IntegrityError as e:raise conflict("食谱幂等键或餐次已被占用") from e
 if not created:response.status_code=200
 return ApiResponse(status="meal_plan",data={"plan":r,"idempotent_replay":not created})
@router.post("/recipes/generate")
def recipe_generate(body:MealPlanGenerateRequest,response:Response,uid:str=Depends(require_user)):
 try:
  draft=run(uid,service.generate_plan,uid,body)
  payload=MealPlanCreate(user_id=uid,plan_date=body.plan_date,target_id=draft.get("target_id"),meals=draft["meals"],source=body.source,idempotency_key=body.idempotency_key)
  result,created=run(uid,service.create_plan,uid,payload)
 except NotFound as e: raise nf() from e
 except ValueError as e: raise HTTPException(422,str(e)) from e
 except IntegrityError as e: raise conflict("食谱幂等键已被占用") from e
 if not created: response.status_code=200
 # Keep knowledge retrieval metadata additive to the persisted recipe. The
 # recipe model remains unchanged; clients can distinguish source facts from
 # generated meal content using these fields.
 knowledge = {
  key: draft[key]
  for key in ("knowledge_facts", "citations", "knowledge_disclaimer", "embedding_mode")
  if key in draft
 }
 return ApiResponse(status="meal_plan",data={"recipe":result,"meal_plan":result,"plan":result,"idempotent_replay":not created,**knowledge})
@router.get("/meal-plans")
def list_plans(plan_date:date|None=Query(None),uid:str=Depends(require_user)):
 # Query through service using a lightweight scoped session.
 from app.data_access.session import SessionLocal
 from .nutrition_models import MealPlan
 from sqlalchemy import select
 with user_scope(uid),SessionLocal() as s:
  q=select(MealPlan).where(MealPlan.user_id==uid).order_by(MealPlan.plan_date.desc(),MealPlan.id.desc())
  if plan_date:q=q.where(MealPlan.plan_date==plan_date)
  rows=s.scalars(q).all(); data=[service._plan_dict(s,p) for p in rows]
 return ApiResponse(status="meal_plans",data={"plans":data})
@router.get("/meal-plans/{plan_id}")
def plan_detail(plan_id:int,uid:str=Depends(require_user)):
 from app.data_access.session import SessionLocal
 from .nutrition_models import MealPlan
 from sqlalchemy import select
 with user_scope(uid),SessionLocal() as s:
  p=s.scalar(select(MealPlan).where(MealPlan.id==plan_id,MealPlan.user_id==uid))
  if not p:raise nf()
  return ApiResponse(status="meal_plan",data={"plan":service._plan_dict(s,p)})
@router.get("/recipes/{plan_id}")
def recipe_detail(plan_id:int,uid:str=Depends(require_user)):
 return plan_detail(plan_id,uid)
@router.post("/meal-plans/{plan_id}/replace-ingredient")
def replace(plan_id:int,body:MealReplaceRequest,uid:str=Depends(require_user)):
 try:r=run(uid,service.replace_item,uid,plan_id,body)
 except NotFound as e:raise nf() from e
 except ValueError as e:raise HTTPException(422,str(e)) from e
 return ApiResponse(status="meal_plan",data={"recipe":r,"meal_plan":r,"plan":r})
@router.post("/recipes/{plan_id}/replace-ingredient")
def recipe_replace(plan_id:int,body:MealReplaceRequest,uid:str=Depends(require_user)): return replace(plan_id,body,uid)
@router.post("/meal-logs",status_code=201)
def create_log(body:MealLogCreate,response:Response,uid:str=Depends(require_user)):
 try:r,created=run(uid,service.create_log,uid,body)
 except NotFound as e: raise nf() from e
 except (ValueError,IntegrityError) as e:raise HTTPException(422 if isinstance(e,ValueError) else 409,str(e)) from e
 if not created:response.status_code=200
 return ApiResponse(status="meal_log",data={"log":r,"idempotent_replay":not created})
@router.get("/meal-logs")
def logs(date_from:date|None=Query(None),date_to:date|None=Query(None),log_date:date|None=Query(None,alias="date"),uid:str=Depends(require_user)):
 if log_date is not None:
  date_from = date_to = log_date
 return ApiResponse(status="meal_logs",data={"logs":run(uid,service.list_logs,uid,date_from,date_to)})
@router.get("/meal-logs/summary")
def log_summary(log_date:date=Query(...,alias="date"),uid:str=Depends(require_user)):
 return ApiResponse(status="meal_log_summary",data={"summary":run(uid,service.summary_logs,uid,log_date)})

# PRD-compatible aliases keep the resource grouped under /meals while the
# shorter /meal-logs routes remain available for clients already using them.
@router.post("/meals/logs",status_code=201)
def meal_log_create(body:MealLogCreate,response:Response,uid:str=Depends(require_user)):
 return create_log(body,response,uid)
@router.get("/meals/logs")
def meal_logs(date_from:date|None=Query(None),date_to:date|None=Query(None),log_date:date|None=Query(None,alias="date"),uid:str=Depends(require_user)):
 if log_date is not None:
  date_from = date_to = log_date
 return logs(date_from, date_to, None, uid)
@router.get("/meals/logs/summary")
def meal_log_summary(log_date:date=Query(...,alias="date"),uid:str=Depends(require_user)):
 return log_summary(log_date,uid)
@router.get("/meals/logs/{log_id}")
def meal_log_detail(log_id:int,uid:str=Depends(require_user)):
 try: return ApiResponse(status="meal_log",data={"log":run(uid,service.get_log,uid,log_id)})
 except NotFound as e: raise nf() from e


# Food photo flow: reference -> vision draft -> explicit user confirmation.
# The reference API accepts only metadata and an opaque object-storage handle;
# original image bytes never enter this service or the audit trail.
def _food_nf() -> HTTPException:
 return HTTPException(404, detail={"code": "not_found", "message": "没有找到这张图片或识别草稿"})

def _food_reference(body: FoodImageReferenceCreate, response: Response, uid: str):
 try:
  result, created = run(uid, food_image_service.create_image_reference, uid, body)
 except (ValueError, IntegrityError) as exc:
  raise HTTPException(422 if isinstance(exc, ValueError) else 409, detail=str(exc)) from exc
 if not created:
  response.status_code = 200
 return ApiResponse(status="food_image_reference", data={"image": result, "idempotent_replay": not created})

@router.post("/food-images", status_code=201)
def food_image_reference(body: FoodImageReferenceCreate, response: Response, uid: str = Depends(require_user)):
 return _food_reference(body, response, uid)

@router.post("/nutrition/food-images", status_code=201)
def nutrition_food_image_reference(body: FoodImageReferenceCreate, response: Response, uid: str = Depends(require_user)):
 return _food_reference(body, response, uid)

async def _food_upload(file: UploadFile, idempotency_key: str, response: Response, uid: str):
 """Hash an upload in memory and discard its bytes after the request.

 The application intentionally has no image blob store.  This endpoint is a
 convenience for the web client: only an opaque ``upload:<sha256>`` reference
 and metadata are persisted, while the optional transient data URL is sent
 separately to the vision endpoint for one request.
 """
 content_type = (file.content_type or "").lower().strip()
 if content_type not in {"image/jpeg", "image/png", "image/webp"}:
  raise HTTPException(415, detail={"code": "unsupported_image_type", "message": "仅支持 JPG、PNG 或 WebP 图片"})
 raw = await file.read(10 * 1024 * 1024 + 1)
 if len(raw) > 10 * 1024 * 1024:
  raise HTTPException(413, detail={"code": "image_too_large", "message": "图片不能超过 10MB"})
 digest = hashlib.sha256(raw).hexdigest()
 key = (idempotency_key or "").strip() or f"upload:{digest}"
 body = FoodImageReferenceCreate(
  image_ref=f"upload:{digest}", sha256=digest, content_type=content_type,
  size_bytes=len(raw), idempotency_key=key,
 )
 return _food_reference(body, response, uid)

@router.post("/food-images/upload", status_code=201)
async def food_image_upload(file: UploadFile = File(...), idempotency_key: str = Form(default=""), response: Response = None, uid: str = Depends(require_user)):
 return await _food_upload(file, idempotency_key, response or Response(), uid)

@router.post("/nutrition/food-images/upload", status_code=201)
async def nutrition_food_image_upload(file: UploadFile = File(...), idempotency_key: str = Form(default=""), response: Response = None, uid: str = Depends(require_user)):
 return await _food_upload(file, idempotency_key, response or Response(), uid)

def _food_image_detail(image_id: int, uid: str):
 try:
  return ApiResponse(status="food_image_reference", data={"image": run(uid, food_image_service.get_image_reference, uid, image_id)})
 except NotFound as exc:
  raise _food_nf() from exc

@router.get("/food-images/{image_id}")
def food_image_detail(image_id: int, uid: str = Depends(require_user)):
 return _food_image_detail(image_id, uid)

@router.get("/nutrition/food-images/{image_id}")
def nutrition_food_image_detail(image_id: int, uid: str = Depends(require_user)):
 return _food_image_detail(image_id, uid)

def _food_recognize(image_id: int, body: FoodRecognitionRequest, response: Response, uid: str):
 try:
  result, created = run(uid, food_image_service.recognize_image, uid, image_id, body)
 except NotFound as exc:
  raise _food_nf() from exc
 except ValueError as exc:
  raise HTTPException(422, detail=str(exc)) from exc
 if not created:
  response.status_code = 200
 return ApiResponse(status="food_recognition_draft", data={"draft": result, "idempotent_replay": not created})

@router.post("/food-images/{image_id}/recognize", status_code=201)
def food_image_recognize(image_id: int, body: FoodRecognitionRequest, response: Response, uid: str = Depends(require_user)):
 return _food_recognize(image_id, body, response, uid)

@router.post("/nutrition/food-images/{image_id}/recognize", status_code=201)
def nutrition_food_image_recognize(image_id: int, body: FoodRecognitionRequest, response: Response, uid: str = Depends(require_user)):
 return _food_recognize(image_id, body, response, uid)

def _food_draft_detail(draft_id: int, uid: str):
 try:
  return ApiResponse(status="food_recognition_draft", data={"draft": run(uid, food_image_service.get_draft, uid, draft_id)})
 except NotFound as exc:
  raise _food_nf() from exc

@router.get("/food-recognition-drafts/{draft_id}")
def food_recognition_draft_detail(draft_id: int, uid: str = Depends(require_user)):
 return _food_draft_detail(draft_id, uid)

@router.get("/nutrition/food-recognition-drafts/{draft_id}")
def nutrition_food_recognition_draft_detail(draft_id: int, uid: str = Depends(require_user)):
 return _food_draft_detail(draft_id, uid)

def _food_confirm(draft_id: int, body: FoodRecognitionConfirm, response: Response, uid: str):
 try:
  log, draft, created = run(uid, food_image_service.confirm_draft, uid, draft_id, body)
 except NotFound as exc:
  raise _food_nf() from exc
 except (ValueError, IntegrityError) as exc:
  raise HTTPException(422 if isinstance(exc, ValueError) else 409, detail=str(exc)) from exc
 if not created:
  response.status_code = 200
 return ApiResponse(status="food_recognition_confirmed", data={"log": log, "draft": draft, "idempotent_replay": not created})

@router.post("/food-recognition-drafts/{draft_id}/confirm", status_code=201)
def food_recognition_confirm(draft_id: int, body: FoodRecognitionConfirm, response: Response, uid: str = Depends(require_user)):
 return _food_confirm(draft_id, body, response, uid)

@router.post("/nutrition/food-recognition-drafts/{draft_id}/confirm", status_code=201)
def nutrition_food_recognition_confirm(draft_id: int, body: FoodRecognitionConfirm, response: Response, uid: str = Depends(require_user)):
 return _food_confirm(draft_id, body, response, uid)

@router.post("/food-recognition-drafts/{draft_id}/reject")
def food_recognition_reject(draft_id: int, uid: str = Depends(require_user)):
 try:
  return ApiResponse(status="food_recognition_draft", data={"draft": run(uid, food_image_service.reject_draft, uid, draft_id)})
 except NotFound as exc:
  raise _food_nf() from exc
