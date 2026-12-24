import uuid

from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse

from src.api.dependencies import get_task_service
from src.schemas.task import TaskStatusResponse, TaskUploadResponse
from src.services.task_service import (
    TaskDatabaseUnavailableError,
    TaskNotFoundError,
    TaskNotReadyError,
    TaskQueueUnavailableError,
    TaskResultMissingError,
    TaskService,
    UnsupportedFileTypeError,
)
from src.storage.file_storage import EmptyFileError, FileTooLargeError

router = APIRouter(prefix="/tasks", tags=["Tasks"])


@router.post(
    "/upload",
    response_model=TaskUploadResponse,
    status_code=status.HTTP_202_ACCEPTED,
)
async def upload_task_file(
    request: Request,
    file: UploadFile = File(...),
    task_service: TaskService = Depends(get_task_service),
) -> TaskUploadResponse:
    request_id = getattr(request.state, "request_id", None)
    try:
        return await task_service.create_task_from_upload(
            filename=file.filename,
            reader=file,
            request_id=request_id,
        )
    except UnsupportedFileTypeError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except EmptyFileError as exc:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(exc),
        ) from exc
    except FileTooLargeError as exc:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail=str(exc),
        ) from exc
    except (TaskDatabaseUnavailableError, TaskQueueUnavailableError) as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc
    finally:
        await file.close()


@router.get(
    "/{task_id}",
    response_model=TaskStatusResponse,
    status_code=status.HTTP_200_OK,
)
async def get_task_status(
    task_id: uuid.UUID,
    task_service: TaskService = Depends(get_task_service),
) -> TaskStatusResponse:
    try:
        return await task_service.get_task_status(task_id)
    except TaskNotFoundError as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TaskDatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc


@router.get(
    "/{task_id}/download",
    status_code=status.HTTP_200_OK,
)
async def download_task_result(
    task_id: uuid.UUID,
    task_service: TaskService = Depends(get_task_service),
) -> FileResponse:
    try:
        record, output_path, media_type = await task_service.get_download_target(task_id)
    except (TaskNotFoundError, TaskResultMissingError) as exc:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=str(exc),
        ) from exc
    except TaskNotReadyError as exc:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=str(exc),
        ) from exc
    except TaskDatabaseUnavailableError as exc:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(exc),
        ) from exc

    # Безопасное имя в Content-Disposition исключает Header Injection и утечку исходного имени
    safe_filename = f"masked_{record.id}{record.file_ext}"
    return FileResponse(
        path=output_path,
        media_type=media_type,
        filename=safe_filename,
    )
