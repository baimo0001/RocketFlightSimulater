"""Public sampling/orchestration API. Single-trial physics lives in kernel.py."""
from .dispersion import default_config, validate_config, project_config, sample_inputs, parameter_preset, run_dispersion

__all__=['default_config','validate_config','project_config','sample_inputs','parameter_preset','run_dispersion']
