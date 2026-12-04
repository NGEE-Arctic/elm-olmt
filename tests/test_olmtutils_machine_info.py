import pytest


@pytest.mark.parametrize("machine_name", ["ch-fe1", "ch-fe2", "chicoma-cpu"])
def test_get_machine_info_detects_chicoma(olmtutils, monkeypatch, machine_name):
    monkeypatch.setenv("USER", "tester")
    machine, rootdir, inputdata, queue, project, hostname, apptainer_bind = \
        olmtutils.get_machine_info(machine_name=machine_name)
    assert machine == "chicoma-cpu"
    assert rootdir == "/lustre/scratch5/tester/E3SM"
    assert inputdata == "/lustre/scratch5/tester/inputdata"
    assert queue == "standard"
