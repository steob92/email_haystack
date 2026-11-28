from typing import List, Literal, Any
from pydantic import BaseModel, model_validator, ValidationError



class Question(BaseModel):
    id : str
    kind : Literal["noul", "choice", "score"]
    choices : List[str]
    levels : List[str]
    text : str

    @model_validator(mode="before")
    @classmethod
    def build_model(cls, data : Any) -> Any:
        if isinstance(data, dict):
            if not data.get("id", "").strip():
                raise ValidationError("No `id` provided")
            if not data.get("text", "").strip():
                raise ValidationError("No `text` provided")
            
            match data.get("kind"):
                case "noul":
                    data['choices'] =[]
                    data['levels'] =[]
                                                            
                case "choice":
                    if isinstance(data.get('choices'), list):
                        if len(data.get('choices', [])) < 1:
                            raise ValidationError("No `choices` provided")
                    else :
                        raise ValidationError("`choices` must be a list")
                    data['levels'] =[]
                                            
                case "score":
                    if isinstance(data.get('levels'), list):
                        if len(data.get('levels', [])) < 1:
                            raise ValidationError("No `levels` provided")
                    else :
                        raise ValidationError("`levels` must be a list")
                    data['choices'] =[]
                case _:
                    raise ValidationError("Incorrect question 'kind'")
        return data


class Questionaire(BaseModel):
    class_name : str
    questions : List[Question]