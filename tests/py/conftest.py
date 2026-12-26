import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "addin"))
sys.path.insert(0, os.path.dirname(__file__))

import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def no_step_is_left_from_another_test():
    """An export begins by forgetting the steps of the one before. Tests that read a part alone don't."""
    from extract import describe
    describe.begin()
