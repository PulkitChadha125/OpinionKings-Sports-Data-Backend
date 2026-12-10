from fastapi import Request, WebSocket

from app.state import AppState


def get_ctx(request: Request) -> AppState:
    return request.app.state.ctx


def get_ws_ctx(websocket: WebSocket) -> AppState:
    return websocket.app.state.ctx

