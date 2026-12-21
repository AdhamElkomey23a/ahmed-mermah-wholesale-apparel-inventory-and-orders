import os
from app import app

# Vercel requires the app to be exposed at module level
application = app

if __name__ == '__main__':
    debug = os.environ.get("FLASK_DEBUG", "1") == "1" and not os.environ.get("VERCEL")
    app.run(host='0.0.0.0', port=int(os.environ.get("PORT", 5001)), debug=debug)
