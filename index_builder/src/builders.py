from typing import Literal, Annotated
from pydantic import Field, create_model, ConfigDict, WithJsonSchema

from src.models import Questionaire, Question



def build_output_type(spec : Questionaire):
    # `spec` is a validated questionnaire loaded from the UI or database.
    fields = {}

    for question in spec.questions:
        match question.kind:
            case "noul":
                answer_type = bool
            case "choice":
                answer_type = Literal[tuple(question.choices)]
            case "score":
                levels = tuple(range(len(question.levels)))
                answer_type = Annotated[
                    Literal[levels],
                    WithJsonSchema({
                        "anyOf": [
                            {
                                "type": "integer",
                                "const": level,
                                "description": meaning,
                            }
                            for level, meaning in enumerate(question.levels)
                        ]
                    }),
                ]
            case _:
                raise ValueError('Type not found in ')

        fields[question.id] = (answer_type, Field(description=question.text))

    return create_model(
        spec.class_name,
        __config__=ConfigDict(extra="forbid"),
        **fields,
    )