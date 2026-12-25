{
  description = "Solus: offline, advisory-only Obsidian recall";
  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";
  outputs = { self, nixpkgs }:
    let
      each = nixpkgs.lib.genAttrs [ "x86_64-linux" "aarch64-linux" ];
    in {
      nixosModules.solus-evolution = import ./evolution.nix;
      devShells = each (system:
        let pkgs = nixpkgs.legacyPackages.${system};
        in {
          default = pkgs.mkShell {
            packages = [ pkgs.git pkgs.python312 pkgs.bubblewrap ];
            SOLUS_SECCOMP_LIB = "${pkgs.lib.getLib pkgs.libseccomp}/lib/libseccomp.so.2";
          };
        });
      packages = each (system:
        let
          pkgs = nixpkgs.legacyPackages.${system};
          python = pkgs.python3.withPackages (ps: [ ps.tkinter ]);
        in {
          solus-reference = pkgs.stdenvNoCC.mkDerivation {
            pname = "solus-reference";
            version = "0.1.0";
            src = ./integrations/vscode;
            dontBuild = true;
            installPhase = ''
              dest="$out/share/vscode/extensions/solus-local.solus-reference"
              mkdir -p "$dest"
              cp package.json extension.js "$dest/"
            '';
            passthru.vscodeExtUniqueId = "solus-local.solus-reference";
          };
          default = pkgs.stdenvNoCC.mkDerivation {
            pname = "solus";
            version = "0.1.0";
            src = self;
            nativeBuildInputs = [ pkgs.makeWrapper ];
            dontBuild = true;
            installPhase = ''
              runHook preInstall
              mkdir -p "$out/lib" "$out/bin"
              cp -r solus "$out/lib/"
              makeWrapper "${python}/bin/python3" "$out/bin/solus" \
                --set PYTHONPATH "$out/lib" --set PYTHONNOUSERSITE 1 --prefix PATH : "${pkgs.lib.makeBinPath [ pkgs.bubblewrap ]}" \
                --add-flags "-P -s -B -m solus"
              makeWrapper "$out/bin/solus" "$out/bin/ctx-ext-solus"
              makeWrapper "$out/bin/solus" "$out/bin/solus-gui" --add-flags "gui"
              runHook postInstall
            '';
            meta.mainProgram = "solus";
          };
        });
    };
}
