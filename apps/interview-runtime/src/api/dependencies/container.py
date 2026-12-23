from typing import Annotated, Protocol

from fastapi import Depends
from starlette.requests import HTTPConnection

from src.application.interfaces.connection_watch_service import IConnectionWatchService
from src.application.interfaces.data_erasure_service import IDataErasureService
from src.application.interfaces.interview_command_service import IInterviewCommandService
from src.application.interfaces.interview_session_service import IInterviewSessionService
from src.application.interfaces.session_result_service import ISessionResultService


class ApiContainer(Protocol):
    interview_session_service: IInterviewSessionService
    interview_command_service: IInterviewCommandService
    connection_watch_service: IConnectionWatchService
    data_erasure_service: IDataErasureService
    session_result_service: ISessionResultService


def get_container(connection: HTTPConnection) -> ApiContainer:
    return connection.app.state.container


ContainerDep = Annotated[ApiContainer, Depends(get_container)]
