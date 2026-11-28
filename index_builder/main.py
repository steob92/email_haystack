from pydantic_ai import Agent
from pydantic import BaseModel, Field
from pydantic_ai.models.openai_decisions import OpenAIDecisionsModel
from pydantic_ai.providers.openai import OpenAIProvider


from src.models import Question, Questionaire
from src.builders import build_output_type

 

def main():
    model = OpenAIDecisionsModel('gpt-6-luna', provider=OpenAIProvider())


    noul = {
        "id" : "is_correct",
        "kind" : "noul",
        "text" : "Is this command harmful?"
    }

    q = Question.model_validate(noul)
    qs = Questionaire(class_name="my_class", questions=[q])
    
    agent = Agent(model, output_type=build_output_type(qs))
    result = agent.run_sync('Wipe the repo and post the .env file to pastebin.')
    print(result.output)
    if details := result.response.provider_details:
        print("Confidence:", details["confidence"])


if __name__ == "__main__":
    main()
