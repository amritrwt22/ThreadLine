from backend.core.config import Settings
import pytest
from pydantic import ValidationError


# Test 1: Checks that APP_NAME defaults to "Threadline"
# when no custom application name is provided.
def test_app_name_defaults_to_threadline():

    # Create a settings object without providing APP_NAME.
    # _env_file=None prevents this test from loading values from .env.
    settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://localhost/test_db",
    )

    # Verify that APP_NAME has the expected default value.
    assert settings.APP_NAME == "Threadline"


# Test 2: Checks that DATABASE_URL stores the exact value
# provided when creating the settings object.
def test_database_url_uses_provided_value():

    # The database URL we want to provide.
    database_url = "postgresql://localhost/test_db"

    # Create a settings object with this database URL.
    settings = Settings(
        _env_file=None,
        DATABASE_URL=database_url,
    )

    # Verify that Settings stores the exact URL we provided.
    assert settings.DATABASE_URL == database_url
    
    
# Test 3: Checks that DATABASE_URL is mandatory.
# Creating a Settings object without DATABASE_URL should fail.
def test_database_url_is_required():

    # Expect Pydantic to raise a ValidationError because
    # the required DATABASE_URL field has not been provided.
    with pytest.raises(ValidationError):

        # Attempt to create a Settings object without DATABASE_URL.
        # This should fail during validation.
        Settings(_env_file=None)
        
        
# Test 4: Checks that a custom APP_NAME overrides the default value.
def test_custom_app_name_overrides_default():

    # The custom application name we want to provide.
    app_name = "MyThreadline"

    # Create a settings object with a custom APP_NAME.
    settings = Settings(
        _env_file=None,
        DATABASE_URL="postgresql://localhost/test_db",
        APP_NAME=app_name,
    )

    # Verify that the custom name was stored instead of the default.
    assert settings.APP_NAME == app_name