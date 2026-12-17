from pydantic import BaseModel, Field


class TopicTextSchema(BaseModel):
    topic_id: str = Field(description="The id from the data.")
    explanation: str = Field(min_length=1, max_length=2000, description="Why the topic has this result.")
    improvement: str = Field(min_length=1, max_length=2000, description="What to study or practise next.")


class ReportTextsSchema(BaseModel):
    summary: str = Field(min_length=1, max_length=2000, description="Two or three sentences about the interview.")
    topic_texts: list[TopicTextSchema] = Field(min_length=1, description="One item for every topic of the data.")
