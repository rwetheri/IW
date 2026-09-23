from dotenv import load_dotenv
import os
load_dotenv()
v = os.environ.get('PORTKEY_API_KEY', '')
print('length:', len(v))
print('starts:', repr(v[:6]))
print('ends:', repr(v[-4:]))
