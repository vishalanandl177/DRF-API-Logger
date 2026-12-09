from fastapi import FastAPI
from api_logger import instrument, LoggerConfig

api = FastAPI()


@api.get('/items/{item_id}')
async def item(item_id: int):
    return {'item_id': item_id}


# Register all routes first. Run: uvicorn examples.universal.fastapi_app:app
app = instrument(api, config=LoggerConfig())
