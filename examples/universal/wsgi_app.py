from api_logger import instrument


def application(environ, start_response):
    start_response('200 OK', [('Content-Type', 'application/json')])
    return [b'{"ok":true}']


app = instrument(application, protocol='wsgi')
