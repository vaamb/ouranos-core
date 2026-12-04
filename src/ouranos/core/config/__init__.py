from __future__ import annotations

from inspect import isclass
import logging
import os
from pathlib import Path
import sys
from typing import Any, Type, TypeAlias

from ouranos import __version__ as version
from ouranos.core.config import consts
from ouranos.core.config.base import BaseConfig, BaseConfigDict
from ouranos.core.logging import configure_logging
from ouranos.core.utils import stripped_warning


class ImmutableDict(dict[str, Any]):
    def __setitem__(self, key: str, value: Any) -> None:
        raise AttributeError

    def __delitem__(self, key: str) -> None:
        raise AttributeError

    def __reduce__(self):
        return ImmutableDict, (dict(self),)

    def update(self, other: dict[str, Any]) -> None:  # ty: ignore[incompatible-method-override]
        raise AttributeError

    def pop(self, key: object, default: Any = None) -> Any:
        raise AttributeError


# Used to be `TypeVar("ConfigDict", BaseConfigDict, ImmutableDict)` but it doesn't work.
# The info from `BaseConfigDict` is more important than the restrictions coming from `ImmutableDict`
ConfigDict = BaseConfigDict
profile_type: TypeAlias = ConfigDict | Type[BaseConfig] | str | None


app_info = {
    "APP_NAME": "Ouranos",
    "VERSION": version,
    "GAIA_CONTRACT": consts.GAIA_CONTRACT,
    "REST_CONTRACT": consts.REST_CONTRACT,
    "SOCKETIO_CONTRACT": consts.SOCKETIO_CONTRACT,
}


class ConfigHelper:
    _config: ConfigDict | None = None

    @classmethod
    def _get_config_class(cls, profile: str | None = None) -> Type[BaseConfig]:
        lookup_dir = os.environ.get("OURANOS_DIR")
        if lookup_dir is not None:
            stripped_warning("Trying to get Ouranos config from 'OURANOS_DIR'.")
        else:
            stripped_warning("Trying to get Ouranos config from current directory.")
            lookup_dir = os.getcwd()

        sys.path.insert(0, str(lookup_dir))

        try:
            import config  # ty: ignore[import-not-found]
        except ImportError as e:
            stripped_warning(
                f"Could not load config module. Error msg: `{e.__class__.__name__}: {e}`")
            if profile is None:
                return BaseConfig
            else:
                raise ValueError(
                    f"No `config.py` file found and config profile {profile} requested"
                )
        else:
            cfgs: dict[str | None, Type[BaseConfig]] = {None: BaseConfig}
            for name in dir(config):
                if not name.startswith("__"):
                    obj = getattr(config, name)
                    if (
                            isclass(obj) and issubclass(obj, BaseConfig)
                            and obj is not BaseConfig
                    ):
                        name = name.lower().replace("config", "").strip("_")
                        if name in ("", "default"):
                            name = None
                        cfgs[name] = obj
            if profile is not None:
                profile = profile.lower().replace("config", "").strip("_")
            cfg: Type[BaseConfig] | None = cfgs.get(profile, None)
            if cfg is None:
                raise ValueError(
                    f"Could not find config profile {profile} in `config.py`"
                )
            return cfg

    @classmethod
    def _config_dict_from_class(cls, config_cls: Type[BaseConfig]) -> dict[str, Any]:
        if not issubclass(config_cls, BaseConfig):
            raise ValueError("'obj' needs to be a subclass of `BaseConfig`")
        config_inst = config_cls()
        config_dict = {}
        for key in dir(config_inst):
            if not key.isupper():
                continue
            attr = getattr(config_inst, key)
            if callable(attr):
                config_dict[key] = attr()
            else:
                config_dict[key] = attr
        return config_dict

    @classmethod
    def config_is_set(cls) -> bool:
        return cls._config is not None

    @classmethod
    def get_config(cls) -> ConfigDict:
        if cls._config is None:
            raise RuntimeError(
                "The variable `config` is accessed before setting up config using "
                "`ouranos.setup_config(profile)`. This could lead to unwanted side "
                "effects"
            )
        return cls._config

    @classmethod
    def set_config(
            cls,
            profile: profile_type = None,
            config_override: dict | None = None,
    ) -> ConfigDict:
        """
        :param profile: name of the config class to use
        :param config_override: Dict to override the config
        :return: An immutable dict
        """
        if cls._config is not None:
            raise RuntimeError("Trying to setup config a second time")
        if isclass(profile) and issubclass(profile, BaseConfig):
            config_cls: Type[BaseConfig] = profile
            config_dict = cls._config_dict_from_class(config_cls)
        elif profile is None or isinstance(profile, str):
            config_cls = cls._get_config_class(profile)
            config_dict = cls._config_dict_from_class(config_cls)
        elif isinstance(profile, ImmutableDict):
            config_dict: dict[str, Any] = {**profile}
        else:
            raise ValueError("Invalid config profile")
        config_override = config_override or {}
        assert config_override is not None
        config_dict.update(config_override)
        config_dict.update(app_info)
        cls._config = ImmutableDict(config_dict)  #ty: ignore[invalid-assignment]
        assert cls._config is not None
        return cls._config

    @classmethod
    def set_config_and_configure_logging(
            cls,
            profile: profile_type = None,
            config_override: dict | None = None,
    ) -> ConfigDict:
        config = cls.set_config(profile, config_override)
        configure_logging(config=config, log_dir=get_log_dir())
        return config

    @classmethod
    def reset_config(cls) -> None:
        if not cls.config_is_set():
            raise ValueError("Cannot reset a non-set config.")
        assert cls._config is not None
        if not cls._config.get("TESTING"):
            raise ValueError("Only testing config can be reset.")
        cls._config = None


setup_config = ConfigHelper.set_config
get_config = ConfigHelper.get_config


class PathsHelper:
    _dirs: dict[str, Path] = {}

    @classmethod
    def _get_dir(cls, dir_name: str) -> Path:
        try:
            return cls._dirs[dir_name]
        except KeyError:
            try:
                config = ConfigHelper.get_config()
                path = Path(config[dir_name])  # ty: ignore[non-literal-typed-dict-key]
            except (TypeError, ValueError):
                raise ValueError(f"Config.{dir_name} is not a valid directory.")
            else:
                if not path.exists():
                    logger = logging.getLogger("ouranos.paths_helper")
                    logger.warning(
                        f"'Config.{dir_name}' variable is set to a non-existing "
                        f"directory, trying to create it.")
                    path.mkdir(parents=True)
                cls._dirs[dir_name] = path
                return path

    @classmethod
    def get_base_dir(cls) -> Path:
        return cls._get_dir("DIR")

    @classmethod
    def get_cache_dir(cls) -> Path:
        return cls._get_dir("CACHE_DIR")

    @classmethod
    def get_log_dir(cls) -> Path:
        return cls._get_dir("LOG_DIR")

    @classmethod
    def get_db_dir(cls) -> Path:
        return cls._get_dir("DB_DIR")

    @classmethod
    def get_static_dir(cls) -> Path:
        return cls._get_dir("STATIC_DIR")

    @classmethod
    def get_wiki_dir(cls) -> Path:
        return cls._get_dir("WIKI_DIR")


get_base_dir = PathsHelper.get_base_dir
get_cache_dir = PathsHelper.get_cache_dir
get_log_dir = PathsHelper.get_log_dir
get_db_dir = PathsHelper.get_db_dir
get_static_dir = PathsHelper.get_static_dir
get_wiki_dir = PathsHelper.get_wiki_dir
