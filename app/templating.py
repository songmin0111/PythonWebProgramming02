from fastapi.templating import Jinja2Templates

# Jinja2는 기본으로 {{ }} 값을 자동 이스케이프해서 XSS를 막아줘요.
templates = Jinja2Templates(directory="app/templates")
