"""P0-3 nutrition persistence and calculation services."""
from __future__ import annotations
import json
from datetime import date, datetime, timezone
from typing import Any
from sqlalchemy import select, delete
from sqlalchemy.exc import IntegrityError
from app import db
from app.data_access import NotFound
from app.data_access.session import SessionLocal
from .nutrition_models import IngredientLibrary, NutritionTarget, MealPlan, MealPlanMeal, MealItem, MealLog, now
from .nutrition_schemas import NutritionTargetCreate, NutritionTargetPatch, MealPlanCreate, MealPlanGenerateRequest, MealReplaceRequest, MealLogCreate

_SEED_INGREDIENTS = (
 {"slug":"rice","name_zh":"大米","category":"主食","calories":346,"protein":7.4,"carbs":77.2,"fat":0.8,"fiber":0.6,"allergens":[],"substitutes":["oats"]},
 {"slug":"oats","name_zh":"燕麦","category":"主食","calories":377,"protein":15.0,"carbs":66.0,"fat":6.7,"fiber":10.1,"allergens":["麸质"],"substitutes":["rice"]},
 {"slug":"chicken-breast","name_zh":"鸡胸肉","category":"protein","calories":133,"protein":24.6,"carbs":0,"fat":3.0,"fiber":0,"allergens":[],"substitutes":["lean-beef","tofu"]},
 {"slug":"lean-beef","name_zh":"瘦牛肉","category":"protein","calories":172,"protein":26.0,"carbs":0,"fat":7.0,"fiber":0,"allergens":[],"substitutes":["chicken-breast","tofu"]},
 {"slug":"tofu","name_zh":"豆腐","category":"豆制品","calories":81,"protein":8.1,"carbs":4.2,"fat":4.7,"fiber":0.4,"allergens":["大豆"],"substitutes":["chicken-breast"]},
 {"slug":"egg","name_zh":"鸡蛋","category":"蛋类","calories":144,"protein":13.3,"carbs":1.3,"fat":8.8,"fiber":0,"allergens":["蛋类"],"substitutes":["tofu"]},
 {"slug":"broccoli","name_zh":"西兰花","category":"蔬菜","calories":34,"protein":2.8,"carbs":6.6,"fat":0.4,"fiber":2.6,"allergens":[],"substitutes":["spinach"]},
 {"slug":"spinach","name_zh":"菠菜","category":"蔬菜","calories":23,"protein":2.9,"carbs":3.6,"fat":0.4,"fiber":2.2,"allergens":[],"substitutes":["broccoli"]},
 {"slug":"banana","name_zh":"香蕉","category":"水果","calories":93,"protein":1.1,"carbs":22.0,"fat":0.3,"fiber":2.6,"allergens":[],"substitutes":["apple"]},
 {"slug":"apple","name_zh":"苹果","category":"水果","calories":53,"protein":0.3,"carbs":13.7,"fat":0.2,"fiber":2.4,"allergens":[],"substitutes":["banana"]},
)

def _json(raw: str | None) -> list[Any]:
 try: value=json.loads(raw or "[]")
 except (TypeError,json.JSONDecodeError): return []
 return value if isinstance(value,list) else []
def _uid(uid: str) -> str:
 value=str(uid or "").strip()
 if not value: raise ValueError("user_id required")
 return value
def _audit(uid: str, action: str, entity_id: int | str | None = None) -> None:
 try:
  from app.agent.harness.traces import record_step
  record_step(thread_id=f"fitness-nutrition:{action}", user_id=uid, intent="fitness_nutrition", tool=action, params={"entity_id":str(entity_id or "")}, result_summary="fitness nutrition operation completed")
 except Exception: return
def _seed() -> None:
 db.init_db()
 if db.ENGINE.dialect.name == "postgresql": return
 with SessionLocal() as s, s.begin():
  existing=set(s.scalars(select(IngredientLibrary.slug)).all())
  for x in _SEED_INGREDIENTS:
   if x["slug"] in existing: continue
   s.add(IngredientLibrary(slug=x["slug"],name_zh=x["name_zh"],category=x["category"],calories_per_100g=x["calories"],protein_per_100g=x["protein"],carbs_per_100g=x["carbs"],fat_per_100g=x["fat"],fiber_per_100g=x["fiber"],unit="g",allergens_json=json.dumps(x["allergens"],ensure_ascii=False),substitutes_json=json.dumps(x["substitutes"],ensure_ascii=False)))
def _ingredient_dict(r):
 return {"id":r.id,"slug":r.slug,"name_zh":r.name_zh,"name":r.name_zh,"aliases":[r.name_zh],"category":r.category,"calories_per_100g":r.calories_per_100g,"protein_per_100g":r.protein_per_100g,"carbs_per_100g":r.carbs_per_100g,"fat_per_100g":r.fat_per_100g,"fiber_per_100g":r.fiber_per_100g,"unit":r.unit,"allergens":_json(r.allergens_json),"substitutes":_json(r.substitutes_json),"common_substitutes":_json(r.substitutes_json),"source":r.source}
def list_ingredients(q=None, category=None, allergen=None):
 _seed(); q=q.strip().lower() if q else None; category=category.strip().lower() if category else None; allergen=allergen.strip().lower() if allergen else None
 with SessionLocal() as s: rows=s.scalars(select(IngredientLibrary).order_by(IngredientLibrary.id)).all()
 out=[]
 for r in rows:
  d=_ingredient_dict(r)
  if q and q not in (d["name_zh"]+d["slug"]+d["category"]).lower(): continue
  if category and d["category"].lower()!=category: continue
  if allergen and not any(allergen in str(a).lower() for a in d["allergens"]): continue
  out.append(d)
 return out
def get_ingredient(iid:int):
 _seed()
 with SessionLocal() as s:
  r=s.get(IngredientLibrary,iid)
  if not r: raise NotFound()
  return _ingredient_dict(r)
def _target_dict(r):
 return {"id":r.id,"version":r.version,"effective_date":r.effective_date.isoformat() if r.effective_date else None,"calories":r.calories,"protein_g":r.protein_g,"carbs_g":r.carbs_g,"fat_g":r.fat_g,"meals_per_day":r.meals_per_day,"allergies":_json(r.allergies_json),"avoid_foods":_json(r.avoid_foods_json),"status":r.status,"source":r.source,"created_at":r.created_at.isoformat() if r.created_at else None,"updated_at":r.updated_at.isoformat() if r.updated_at else None}
def create_target(uid:str,payload:NutritionTargetCreate):
 uid=_uid(uid); db.init_db()
 with SessionLocal() as s, s.begin():
  existing=s.scalar(select(NutritionTarget).where(NutritionTarget.user_id==uid,NutritionTarget.idempotency_key==payload.idempotency_key))
  if existing: return _target_dict(existing),False
  version=(s.scalar(select(NutritionTarget.version).where(NutritionTarget.user_id==uid).order_by(NutritionTarget.version.desc()).limit(1)) or 0)+1
  d=payload.model_dump(exclude={"user_id","allergies","avoid_foods","idempotency_key"})
  row=NutritionTarget(user_id=uid,version=version,allergies_json=json.dumps(payload.allergies,ensure_ascii=False),avoid_foods_json=json.dumps(payload.avoid_foods,ensure_ascii=False),idempotency_key=payload.idempotency_key,**d)
  s.add(row); s.flush(); result=_target_dict(row)
 _audit(uid,"nutrition.target.create",result["id"]); return result,True
def calculate_target(uid: str, payload: Any):
    """Derive a practical target from explicit values or the local profile."""
    uid = _uid(uid)
    profile = db.read_profile_data(uid)
    try:
        from .service import get_profile
        profile = {**profile, **(get_profile(uid).get("profile") or {})}
    except Exception:
        # Calculation remains available when the optional fitness profile is
        # incomplete; it falls back to conservative local defaults below.
        pass
    weight = float(profile.get("weight_kg") or 70)
    calories = payload.calories or round(weight * (30 if profile.get("primary_goal") in {"muscle_gain", "增肌"} else 28))
    protein = payload.protein_g or round(weight * 1.6, 1)
    fat = payload.fat_g or round(calories * 0.25 / 9, 1)
    carbs = payload.carbs_g or round(max(0, (calories - protein * 4 - fat * 9) / 4), 1)
    from .nutrition_schemas import NutritionTargetCreate
    target = NutritionTargetCreate(user_id=uid, effective_date=payload.effective_date, calories=calories, protein_g=protein, carbs_g=carbs, fat_g=fat, meals_per_day=payload.meals_per_day, allergies=payload.allergies, avoid_foods=payload.avoid_foods, source=payload.source, idempotency_key=payload.idempotency_key)
    return create_target(uid, target)
def list_targets(uid:str):
 uid=_uid(uid); db.init_db()
 with SessionLocal() as s: return [_target_dict(r) for r in s.scalars(select(NutritionTarget).where(NutritionTarget.user_id==uid).order_by(NutritionTarget.version.desc())).all()]
def get_target(uid: str, target_id: int):
 uid = _uid(uid); db.init_db()
 with SessionLocal() as s:
  row = s.scalar(select(NutritionTarget).where(NutritionTarget.id == target_id, NutritionTarget.user_id == uid))
  if row is None:
   raise NotFound()
  return _target_dict(row)
def update_target(uid:str,target_id:int,payload:NutritionTargetPatch):
 uid=_uid(uid); db.init_db()
 with SessionLocal() as s, s.begin():
  old=s.scalar(select(NutritionTarget).where(NutritionTarget.id==target_id,NutritionTarget.user_id==uid))
  if not old: raise NotFound()
  if payload.idempotency_key:
   replay=s.scalar(select(NutritionTarget).where(NutritionTarget.user_id==uid,NutritionTarget.idempotency_key==payload.idempotency_key))
   if replay: return _target_dict(replay)
  values=payload.model_dump(exclude_unset=True,exclude={"user_id","allergies","avoid_foods","idempotency_key"})
  nextver=(s.scalar(select(NutritionTarget.version).where(NutritionTarget.user_id==uid).order_by(NutritionTarget.version.desc()).limit(1)) or old.version)+1
  row=NutritionTarget(
   user_id=uid,
   version=nextver,
   effective_date=values.get("effective_date", old.effective_date),
   calories=values.get("calories", old.calories),
   protein_g=values.get("protein_g", old.protein_g),
   carbs_g=values.get("carbs_g", old.carbs_g),
   fat_g=values.get("fat_g", old.fat_g),
   meals_per_day=values.get("meals_per_day", old.meals_per_day),
   allergies_json=json.dumps(payload.allergies if payload.allergies is not None else _json(old.allergies_json), ensure_ascii=False),
   avoid_foods_json=json.dumps(payload.avoid_foods if payload.avoid_foods is not None else _json(old.avoid_foods_json), ensure_ascii=False),
   source=payload.source or old.source,
   idempotency_key=payload.idempotency_key,
  )
  old.status="superseded"; s.add(row); s.flush(); result=_target_dict(row)
 _audit(uid,"nutrition.target.update",target_id); return result
def _nutrient(i, grams):
 scale=grams/100
 return {"calories":round(i.calories_per_100g*scale,2),"protein_g":round(i.protein_per_100g*scale,2),"carbs_g":round(i.carbs_per_100g*scale,2),"fat_g":round(i.fat_per_100g*scale,2)}
def _meal_dict(s, m):
 items=[]
 for i in s.scalars(select(MealItem).where(MealItem.meal_id==m.id,MealItem.user_id==m.user_id).order_by(MealItem.id)).all():
  ing=s.get(IngredientLibrary,i.ingredient_id); item_dict={"id":i.id,"ingredient":_ingredient_dict(ing) if ing else {"id":i.ingredient_id},"ingredient_id":i.ingredient_id,"name":ing.name_zh if ing else "","grams":i.grams,"calories":i.calories,"protein_g":i.protein_g,"carbs_g":i.carbs_g,"fat_g":i.fat_g}; items.append(item_dict)
 return {"id":m.id,"meal_type":m.meal_type,"calories":m.calories,"protein_g":m.protein_g,"carbs_g":m.carbs_g,"fat_g":m.fat_g,"notes":m.notes,"items":items}
def _plan_dict(s,p):
 meals=[_meal_dict(s,m) for m in s.scalars(select(MealPlanMeal).where(MealPlanMeal.meal_plan_id==p.id,MealPlanMeal.user_id==p.user_id).order_by(MealPlanMeal.sequence)).all()]
 total={k:round(sum(m[k] for m in meals),2) for k in ("calories","protein_g","carbs_g","fat_g")}
 target=s.get(NutritionTarget,p.target_id) if p.target_id else None
 diff={k:round(total[k]-getattr(target,k),2) if target else None for k in ("calories","protein_g","carbs_g","fat_g")}
 plan_date = p.plan_date.isoformat() if p.plan_date else None
 return {"id":p.id,"plan_date":plan_date,"date":plan_date,"target_id":p.target_id,"status":p.status,"notes":p.notes,"meals":meals,"nutrition_total":total,"nutrition_summary":total,"target_difference":diff,"source":p.source}
def _check_allowed(target,ing):
 if not target:return
 blocked={str(x).strip().lower() for x in _json(target.avoid_foods_json)+_json(target.allergies_json) if str(x).strip()}
 name = ing.name_zh.lower()
 allergens = [str(a).lower() for a in _json(ing.allergens_json)]
 if any(token in name or token in allergen for token in blocked for allergen in [name, *allergens]):
  raise ValueError("食材与过敏或忌口冲突")
def create_plan(uid:str,payload:MealPlanCreate):
 uid=_uid(uid); _seed(); db.init_db()
 with SessionLocal() as s, s.begin():
  existing=s.scalar(select(MealPlan).where(MealPlan.user_id==uid,MealPlan.plan_date==payload.plan_date,MealPlan.idempotency_key==payload.idempotency_key))
  if existing:return _plan_dict(s,existing),False
  target=s.get(NutritionTarget,payload.target_id) if payload.target_id else None
  if payload.target_id and (not target or target.user_id!=uid): raise NotFound()
  p=MealPlan(user_id=uid,plan_date=payload.plan_date,target_id=payload.target_id,notes=payload.notes,source=payload.source,idempotency_key=payload.idempotency_key); s.add(p); s.flush()
  seen=set()
  for seq,meal in enumerate(payload.meals,1):
   if meal.meal_type in seen: raise ValueError("餐次不能重复")
   seen.add(meal.meal_type); m=MealPlanMeal(user_id=uid,meal_plan_id=p.id,meal_type=meal.meal_type,sequence=seq,notes=meal.notes,source=payload.source); s.add(m); s.flush()
   for item in meal.items:
    ing=s.get(IngredientLibrary,item.ingredient_id)
    if not ing: raise NotFound()
    _check_allowed(target,ing); n=_nutrient(ing,item.grams); s.add(MealItem(user_id=uid,meal_id=m.id,ingredient_id=ing.id,grams=item.grams,**n,source=payload.source)); m.calories+=n["calories"]; m.protein_g+=n["protein_g"]; m.carbs_g+=n["carbs_g"]; m.fat_g+=n["fat_g"]
  s.flush(); result=_plan_dict(s,p); plan_id=p.id
 _audit(uid,"nutrition.plan.create",plan_id); return result,True
def generate_plan(uid:str,payload:MealPlanGenerateRequest):
 uid=_uid(uid); _seed(); db.init_db()
 with SessionLocal() as s:
  target=s.get(NutritionTarget,payload.target_id) if payload.target_id else s.scalar(select(NutritionTarget).where(NutritionTarget.user_id==uid,NutritionTarget.status=="active").order_by(NutritionTarget.version.desc()))
  if target and target.user_id!=uid: raise NotFound()
  foods=s.scalars(select(IngredientLibrary).order_by(IngredientLibrary.id)).all(); allowed=[]
  for f in foods:
   try:_check_allowed(target,f); allowed.append(f)
   except ValueError:continue
  if not allowed: raise ValueError("没有满足过敏和忌口条件的食材")
  meals=[]; grams=max(50,round((target.calories if target else 2000)/(len(payload.meal_types)*max(1,len(allowed)))))
  for idx,mt in enumerate(payload.meal_types):
   ing=allowed[idx%len(allowed)]; meals.append({"meal_type":mt,"items":[{"ingredient_id":ing.id,"grams":grams}],"notes":"系统生成，请按个人偏好调整"})
 result = {"plan_date":payload.plan_date.isoformat(),"target_id":target.id if target else None,"meals":meals,"idempotency_key":payload.idempotency_key}
 try:
  from .knowledge_service import citations_for
  facts = citations_for(uid, ["饮食原则", "食材说明", "过敏和安全提示"], knowledge_base=None, top_k=4)
 except Exception:
  facts = []
 result["knowledge_facts"] = facts
 result["citations"] = facts
 return result
def replace_item(uid:str,plan_id:int,payload:MealReplaceRequest):
 uid=_uid(uid); _seed(); db.init_db()
 with SessionLocal() as s, s.begin():
  p=s.scalar(select(MealPlan).where(MealPlan.id==plan_id,MealPlan.user_id==uid)); item=s.scalar(select(MealItem).where(MealItem.id==payload.meal_item_id,MealItem.user_id==uid))
  if not p or not item: raise NotFound()
  if item.replacement_idempotency_key == payload.idempotency_key:
   return _plan_dict(s, p)
  reused=s.scalar(select(MealItem).where(MealItem.user_id==uid,MealItem.replacement_idempotency_key==payload.idempotency_key,MealItem.id!=item.id))
  if reused:
   raise ValueError("食材替换幂等键已用于其他食材")
  meal=s.scalar(select(MealPlanMeal).where(MealPlanMeal.id==item.meal_id,MealPlanMeal.meal_plan_id==p.id,MealPlanMeal.user_id==uid)); ing=s.get(IngredientLibrary,payload.replacement_ingredient_id); target=s.get(NutritionTarget,p.target_id) if p.target_id else None
  if not meal or not ing: raise NotFound()
  _check_allowed(target,ing); grams=payload.grams or item.grams; old=_nutrient(s.get(IngredientLibrary,item.ingredient_id),item.grams); new=_nutrient(ing,grams)
  for k in ("calories","protein_g","carbs_g","fat_g"): setattr(meal,k,getattr(meal,k)-old[k]+new[k])
  item.replaced_from_id=item.id; item.replacement_idempotency_key=payload.idempotency_key; item.ingredient_id=ing.id; item.grams=grams; [setattr(item,k,new[k]) for k in ("calories","protein_g","carbs_g","fat_g")]; item.updated_at=now(); meal.updated_at=now(); p.updated_at=now(); s.flush(); result=_plan_dict(s,p)
 _audit(uid,"nutrition.plan.replace",plan_id); return result
def create_log(uid:str,payload:MealLogCreate):
 uid=_uid(uid); db.init_db()
 with SessionLocal() as s, s.begin():
  old=s.scalar(select(MealLog).where(MealLog.user_id==uid,MealLog.idempotency_key==payload.idempotency_key))
  if old:return _log_dict(old),False
  if payload.meal_plan_id is not None:
   plan=s.scalar(select(MealPlan).where(MealPlan.id==payload.meal_plan_id,MealPlan.user_id==uid))
   if plan is None: raise NotFound()
   if plan.plan_date != payload.log_date: raise ValueError("打卡日期必须与食谱日期一致")
   if payload.meal_id is not None:
    meal=s.scalar(select(MealPlanMeal).where(MealPlanMeal.id==payload.meal_id,MealPlanMeal.meal_plan_id==plan.id,MealPlanMeal.user_id==uid))
    if meal is None: raise NotFound()
    if meal.meal_type != payload.meal_type: raise ValueError("打卡餐次与食谱餐次不一致")
  elif payload.meal_id is not None:
   raise ValueError("提供 meal_id 时必须同时提供 meal_plan_id")
  d=payload.model_dump(exclude={"user_id"}); r=MealLog(user_id=uid,**d); s.add(r); s.flush(); result=_log_dict(r)
 _audit(uid,"nutrition.log.create",result["id"]); return result,True
def _log_dict(r):
 return {"id":r.id,"log_date":r.log_date.isoformat() if r.log_date else None,"date":r.log_date.isoformat() if r.log_date else None,"meal_type":r.meal_type,"meal_plan_id":r.meal_plan_id,"meal_id":r.meal_id,"actual_calories":r.actual_calories,"actual_protein_g":r.actual_protein_g,"actual_carbs_g":r.actual_carbs_g,"actual_fat_g":r.actual_fat_g,"portion_grams":r.portion_grams,"image_ref":r.image_ref,"notes":r.notes,"completed":r.completed,"status":r.status,"source":r.source}
def list_logs(uid:str,date_from=None,date_to=None):
 uid=_uid(uid); db.init_db()
 with SessionLocal() as s:
  q=select(MealLog).where(MealLog.user_id==uid).order_by(MealLog.log_date.desc(),MealLog.id.desc())
  if date_from:q=q.where(MealLog.log_date>=date_from)
  if date_to:q=q.where(MealLog.log_date<=date_to)
  return [_log_dict(r) for r in s.scalars(q).all()]
def get_log(uid: str, log_id: int):
 uid = _uid(uid); db.init_db()
 with SessionLocal() as s:
  row = s.scalar(select(MealLog).where(MealLog.id == log_id, MealLog.user_id == uid))
  if row is None:
   raise NotFound()
  return _log_dict(row)
def summary_logs(uid:str,log_date:date):
 rows=list_logs(uid,log_date,log_date); keys=("actual_calories","actual_protein_g","actual_carbs_g","actual_fat_g")
 totals={k:round(sum(r[k] or 0 for r in rows),2) for k in keys}
 return {"date":log_date.isoformat(),"meal_count":len(rows),"completed_count":sum(1 for r in rows if r["completed"]),"nutrition_total":totals,"calories":totals["actual_calories"],"protein_g":totals["actual_protein_g"],"carbs_g":totals["actual_carbs_g"],"fat_g":totals["actual_fat_g"],"logs":rows}
