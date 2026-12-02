from typing import List, Literal, Any
from pydantic import BaseModel, model_validator

EntryIdField = Literal["message_id", "subject"]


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
            data = data.copy()
            if not isinstance(data.get("id"), str) or not data["id"].strip():
                raise ValueError("No `id` provided")
            if not isinstance(data.get("text"), str) or not data["text"].strip():
                raise ValueError("No `text` provided")
            
            match data.get("kind"):
                case "noul":
                    data['choices'] =[]
                    data['levels'] =[]
                                                            
                case "choice":
                    if isinstance(data.get('choices'), list):
                        if len(data.get('choices', [])) < 1:
                            raise ValueError("No `choices` provided")
                    else :
                        raise ValueError("`choices` must be a list")
                    data['levels'] =[]
                                            
                case "score":
                    if isinstance(data.get('levels'), list):
                        if len(data.get('levels', [])) < 1:
                            raise ValueError("No `levels` provided")
                    else :
                        raise ValueError("`levels` must be a list")
                    data['choices'] =[]
                case _:
                    raise ValueError("Incorrect question 'kind'")
        return data


class Questionaire(BaseModel):
    class_name : str
    questions : List[Question]
    id_field: EntryIdField | None = None
