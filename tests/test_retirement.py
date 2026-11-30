"""The maintained runtime must not regain a direct AWS or regional path."""

from pathlib import Path


def test_runtime_has_no_direct_aws_discovery_or_region_map_writes():
    root = Path(__file__).resolve().parents[1]
    assert not (root / "internal/bedrock").joinpath("bedrock.go").exists()
    assert not (root / "src/pi_model_sync/bedrock.py").exists()
    for directory, suffix in (("src", ".py"), ("internal", ".go"), ("cmd", ".go")):
        for path in (root / directory).rglob(f"*{suffix}"):
            if path.name.endswith("_test.go"):
                continue
            text = path.read_text()
            for retired in ("boto3", "bedrock-models.json", "AWS_PROFILE", "AWS_REGION", "BEDROCK_REGIONS", '"aws"'):
                assert retired not in text, f"{path}: retired runtime path {retired}"


def test_configuration_ignores_retired_environment(tmp_path):
    from pi_model_sync.paths import Config

    cfg = Config.from_env(
        {
            "DOTFILES": str(tmp_path),
            "AWS_PROFILE": "absent",
            "AWS_REGION": "invalid",
            "BEDROCK_REGIONS": "duplicate duplicate",
            "BEDROCK_MODELS_JSON": "/not-used",
        }
    )
    assert not hasattr(cfg, "aws_profile")
    assert not hasattr(cfg, "regions")
    assert not hasattr(cfg, "bedrock_models_json")
