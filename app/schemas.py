from typing import Any
from pydantic import BaseModel, Field, AliasChoices, ConfigDict, model_validator

class Point(BaseModel):
    lat:float=Field(ge=-90,le=90,allow_inf_nan=False,validation_alias=AliasChoices("lat","latitude"))
    lng:float=Field(ge=-180,le=180,allow_inf_nan=False,validation_alias=AliasChoices("lng","lon","longitude"))
class Actors(BaseModel):
    riders:int=Field(ge=0,le=500)
    restaurants:int=Field(ge=0,le=500)
    customers:int=Field(ge=0,le=500)
    near:Point
    rider_capacity:int=Field(default=2,ge=1,le=20)
class CreateOrder(BaseModel):
    model_config=ConfigDict(extra="ignore")
    restaurant_id:str=Field(min_length=1,max_length=100,validation_alias=AliasChoices("restaurant_id","restaurantId"))
    items:list[dict[str,Any]]=Field(default_factory=list,max_length=100)
    total:float|None=Field(default=None,gt=0,le=1000000,allow_inf_nan=False,validation_alias=AliasChoices("total","amount","total_amount"))
    pickup:Point|None=Field(default=None,validation_alias=AliasChoices("pickup","pickup_location","restaurant_location"))
    delivery:Point|None=Field(default=None,validation_alias=AliasChoices("delivery","dropoff","drop","delivery_location","dropoff_location","customer_location","destination"))
    @model_validator(mode="before")
    @classmethod
    def coordinates(cls,data):
        if isinstance(data,dict):
            data=dict(data)
            for name, prefixes in (("pickup",("pickup","restaurant")),("delivery",("delivery","dropoff","drop","customer"))):
                if name not in data:
                    for p in prefixes:
                        if p+"_lat" in data and p+"_lng" in data:
                            data[name]={"lat":data[p+"_lat"],"lng":data[p+"_lng"]}; break
        return data
class Status(BaseModel):
    status:str=Field(min_length=1,max_length=30,validation_alias=AliasChoices("status","new_status"))
from typing import Literal
class Ask(BaseModel):
    language:Literal["auto","en","ta","tanglish"]="auto"
    order_id:str=Field(min_length=1,max_length=100,validation_alias=AliasChoices("order_id","orderId"))
    question:str=Field(min_length=1,max_length=1000,validation_alias=AliasChoices("question","message","query"))
class Login(BaseModel):
    username:str=Field(min_length=1,max_length=100)
    password:str=Field(min_length=1,max_length=200)
class Register(Login):
    role:str
    capacity:int=Field(default=2,ge=1,le=20)
    location:Point|None=None

class PaymentData(BaseModel):
    order_id: str = Field(min_length=1,max_length=100)
    amount: float = Field(gt=0)

class PaymentEvent(BaseModel):
    id: str = Field(min_length=1,max_length=200)
    type: Literal["payment.succeeded"]
    data: PaymentData
