from flask import Flask
from api_logger import instrument


def create_app():
    app = Flask(__name__)

    @app.get('/items/<int:item_id>')
    def item(item_id):
        return {'item_id': item_id}

    return instrument(app)


# Run: waitress-serve --call examples.universal.flask_app:create_app
