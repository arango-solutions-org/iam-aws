"""Unit tests for scripts/_common.py (no database needed)."""

import pytest

import _common
from _common import (
    ConfigError,
    aws_database_name,
    connect,
    database_name,
    load_env,
    ontology_database_name,
    parse_env_file,
    parser,
)


def write(tmp_path, text):
    path = tmp_path / ".env"
    path.write_text(text)
    return path


def test_parse_env_file_WhenMixedSyntax_ShouldParseValuesAndSkipNoise(tmp_path):
    path = write(tmp_path, "\n".join([
        "# comment",
        "",
        "ARANGO_ENDPOINT=http://localhost:8529",
        'ARANGO_PASSWORD="p=ss word"',
        "ARANGO_USER='alice'",
        "export SYNTHETIC_SEED=7",
        "not a pair",
        "ARANGO_DATABASE=",
    ]))
    assert parse_env_file(path) == {
        "ARANGO_ENDPOINT": "http://localhost:8529",
        "ARANGO_PASSWORD": "p=ss word",
        "ARANGO_USER": "alice",
        "SYNTHETIC_SEED": "7",
        "ARANGO_DATABASE": "",
    }


def test_parse_env_file_WhenMissing_ShouldReturnEmpty(tmp_path):
    assert parse_env_file(tmp_path / "absent.env") == {}


def test_load_env_WhenProcessEnvSet_ShouldOverrideFileForKnownPrefixesOnly(tmp_path):
    path = write(tmp_path, "ARANGO_ENDPOINT=http://localhost:8529\nARANGO_DATABASE=IAM\n")
    env = load_env(path, environ={"ARANGO_DATABASE": "scratch", "HOME": "/x",
                                  "SYNTHETIC_SEED": "9"})
    assert env["ARANGO_ENDPOINT"] == "http://localhost:8529"
    assert env["ARANGO_DATABASE"] == "scratch"
    assert env["SYNTHETIC_SEED"] == "9"
    assert "HOME" not in env


def test_load_env_WhenNoFileButEnvironment_ShouldSucceed(tmp_path):
    env = load_env(tmp_path / "absent.env", environ={"ARANGO_ENDPOINT": "http://localhost:8529"})
    assert env["ARANGO_ENDPOINT"] == "http://localhost:8529"


@pytest.mark.parametrize("file_text", ["", "ARANGO_ENDPOINT=\n"])
def test_load_env_WhenEndpointMissingOrEmpty_ShouldRaiseReadableConfigError(tmp_path, file_text):
    with pytest.raises(ConfigError) as exc:
        load_env(write(tmp_path, file_text), environ={})
    assert "ARANGO_ENDPOINT is not set" in str(exc.value)
    assert isinstance(exc.value, SystemExit)


def test_database_names_WhenUnsetOrEmpty_ShouldUseDefaults():
    assert database_name({}) == "IAM"
    assert database_name({"ARANGO_DATABASE": ""}) == "IAM"
    assert database_name({"ARANGO_DATABASE": "other"}) == "other"
    assert ontology_database_name({}) == "IAM_ONTOLOGY"
    assert ontology_database_name({"ARANGO_ONTOLOGY_DATABASE": "onto2"}) == "onto2"
    assert aws_database_name({}) == "IAM_AWS"
    assert aws_database_name({"ARANGO_AWS_DATABASE": "aws2"}) == "aws2"


def test_connect_WhenCalled_ShouldTargetRequestedDatabaseAndAnnounceIt(capsys):
    # python-arango does not contact the server until a request is made, so this
    # exercises the real client without a database.
    env = {"ARANGO_ENDPOINT": "http://localhost:1", "ARANGO_USER": "", "ARANGO_DATABASE": "app"}
    db = connect(env)
    assert db.name == "app"
    assert db.username == _common.DEFAULT_USER
    assert connect(env, "_system").name == "_system"
    err = capsys.readouterr().err
    assert "[iam] http://localhost:1 / app" in err
    assert "[iam] http://localhost:1 / _system" in err


def test_parser_WhenHelpRequested_ShouldExitZeroAndShowDocstring(capsys):
    with pytest.raises(SystemExit) as exc:
        parser("Drops everything.\n\nDetails here.").parse_args(["--help"])
    assert exc.value.code == 0
    assert "Drops everything." in capsys.readouterr().out


def test_parser_WhenUnknownFlag_ShouldExitNonZero():
    with pytest.raises(SystemExit) as exc:
        parser("doc").parse_args(["--resett"])
    assert exc.value.code == 2


def test_suites_ShouldNameEachGraphItsQueriesAndItsDatabase():
    pg, aws = _common.SUITES["pg"], _common.SUITES["aws"]
    assert (pg.graph, aws.graph) == ("IAM_DEMO", "IAM_AWS")
    assert pg.query_dir.name == "pg" and aws.query_dir.name == "aws"
    assert len(list(pg.query_dir.glob("q*.aql"))) == len(list(aws.query_dir.glob("q*.aql"))) == 13
    env = {"ARANGO_DATABASE": "app", "ARANGO_AWS_DATABASE": "mapped"}
    assert (pg.database(env), aws.database(env)) == ("app", "mapped")
    assert (pg.database({}), aws.database({})) == ("IAM", "IAM_AWS")
    # keys of installed Visualizer documents must not collide if both graphs share a database
    assert pg.key_prefix != aws.key_prefix and not aws.key_prefix.startswith(pg.key_prefix + "_q")


def test_suite_argument_ShouldDefaultToTheApplicationGraphAndRejectUnknownSuites():
    ap = _common.parser("doc")
    _common.suite_argument(ap)
    assert ap.parse_args([]).suite == "pg"
    assert ap.parse_args(["--suite", "aws"]).suite == "aws"
    with pytest.raises(SystemExit) as exc:
        ap.parse_args(["--suite", "nope"])
    assert exc.value.code != 0
