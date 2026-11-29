import time
from fastapi import FastAPI
from pydantic import BaseModel, Field

from src.engine.masker import DataMasker

# Создаём само приложение FastAPI
app = FastAPI(
    title="Data Anonymizer API",
    description="Сервис для автоматического маскирования чувствительных данных",
    version="0.1.0",
)


# Описываем, какой JSON мы ЖДЁМ от клиента
class MaskRequest(BaseModel):
    text: str = Field(
        ...,
        min_length=1,
        max_length=10000,
        examples=["Пиши на artem@gmail.com, тел +7 (999) 123-45-67, карта 4111-1111-1111-1111"],
    )
    mask_char: str = Field(default="*", min_length=1, max_length=1)


# Описываем, какой JSON мы ОТДАДИМ обратно
class MaskResponse(BaseModel):
    masked_text: str
    processing_time_ms: float


# Сам эндпоинт
@app.post("/api/v1/mask/text", response_model=MaskResponse)
def mask_text_endpoint(request: MaskRequest):
    start_time = time.perf_counter()

    masker = DataMasker(mask_char=request.mask_char)
    masked = masker.mask_text(request.text)

    elapsed_ms = round((time.perf_counter() - start_time) * 1000, 3)

    return MaskResponse(
        masked_text=masked,
        processing_time_ms=elapsed_ms,
    )