def test_core_delimiter_matches_the_host():
    from conftest import load_plugin
    from tools.memory_tool_store import ENTRY_DELIMITER
    import sys
    load_plugin()
    assert sys.modules["memory_chain.chain_core"].ENTRY_DELIMITER == ENTRY_DELIMITER
