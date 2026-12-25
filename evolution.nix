{ config, lib, pkgs, ... }:
let
  cfg = config.services.solus-evolution;
  source = lib.fileset.toSource {
    root = ./.;
    fileset = lib.fileset.unions [ ./tools ./solus ];
  };
in {
  options.services.solus-evolution = {
    enable = lib.mkEnableOption "Solus background arithmetic experiments";
    model = lib.mkOption { type = lib.types.str; default = "qwen3:8b"; };
    port = lib.mkOption { type = lib.types.port; default = 11434; };
  };

  config = lib.mkIf cfg.enable {
    systemd.services.solus-evolution = {
      description = "Solus background arithmetic experiments";
      wantedBy = [ "multi-user.target" ];
      after = [ "ollama.service" ];
      path = [ pkgs.git ];
      environment = {
        SOLUS_MODEL = cfg.model;
        SOLUS_PORT = toString cfg.port;
        SOLUS_SECCOMP_LIB = "${pkgs.lib.getLib pkgs.libseccomp}/lib/libseccomp.so.2";
        GIT_CONFIG_NOSYSTEM = "1";
        GIT_CONFIG_GLOBAL = "/dev/null";
      };
      serviceConfig = {
        ExecStart = "${pkgs.python312}/bin/python3 -B -s ${source}/tools/background.py";
        DynamicUser = true;
        StateDirectory = "solus-evolution";
        StateDirectoryMode = "0700";
        Restart = "on-failure";
        RestartSec = "30s";
        TimeoutStopSec = "10s";
        Nice = 15;
        CPUWeight = 10;
        MemoryMax = "768M";
        TasksMax = 32;
        PrivateTmp = true;
        PrivateDevices = true;
        ProtectSystem = "strict";
        ProtectHome = true;
        NoNewPrivileges = true;
        RestrictAddressFamilies = [ "AF_UNIX" "AF_INET" ];
        IPAddressDeny = "any";
        IPAddressAllow = "localhost";
      };
    };
  };
}
