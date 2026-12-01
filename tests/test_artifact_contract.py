from hybrid_agent.artifact_contract import infer_artifact_contract


def test_infers_directory_and_final_name():
    text = ("……将下载的文件拷贝到 D:\\gui_agent_EXE\\gui_agent\\samples\\browser-017\\output 目录，"
            "下载完成后关闭浏览器\n将文件重命名为“AcceptanceDetailBySinglePo.xlsx”。")
    directory, expected = infer_artifact_contract(text)
    assert directory == r"D:\gui_agent_EXE\gui_agent\samples\browser-017\output"
    assert expected == [directory + r"\AcceptanceDetailBySinglePo.xlsx"]


def test_keeps_explicit_contract():
    directory, expected = infer_artifact_contract(
        "重命名为“x.xlsx”", r"D:\out", [r"D:\out\given.xlsx"])
    assert directory == r"D:\out"
    assert expected == [r"D:\out\given.xlsx"]


def test_no_contract_is_empty():
    assert infer_artifact_contract("打开 https://example.com 读出标题") == ("", [])
