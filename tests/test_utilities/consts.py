from tests.test_utilities.ports import port_of_its_own

# Where the LedFx listens that conftest starts for the whole session
BASE_HOST = "127.0.0.1"
BASE_PORT = port_of_its_own()
SERVER_PATH = f"{BASE_HOST}:{BASE_PORT}"
