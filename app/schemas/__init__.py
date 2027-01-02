from pydantic import BaseModel, ConfigDict


class StrictInputModel(BaseModel):
    """Base model for API request payloads that strips surrounding whitespace."""

    model_config = ConfigDict(str_strip_whitespace=True)
