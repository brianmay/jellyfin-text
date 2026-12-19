{
  description = "Export Jellyfin playlists to editable plain text and import them back";

  inputs.nixpkgs.url = "github:NixOS/nixpkgs/nixos-unstable";

  outputs =
    { self, nixpkgs }:
    let
      systems = [
        "x86_64-linux"
        "aarch64-linux"
        "x86_64-darwin"
        "aarch64-darwin"
      ];
      forAllSystems = nixpkgs.lib.genAttrs systems;
      pkgsFor = system: nixpkgs.legacyPackages.${system};
      pyproject = (builtins.fromTOML (builtins.readFile ./pyproject.toml)).project;
    in
    {
      packages = forAllSystems (
        system:
        let
          jellyfin-text = (pkgsFor system).python3Packages.buildPythonApplication {
            pname = "jellyfin-text";
            version = pyproject.version;
            src = self;
            format = "pyproject";
            nativeBuildInputs = [ (pkgsFor system).python3Packages.setuptools ];
            doCheck = false; # unit tests run through the flake check below
            meta = {
              mainProgram = "jellyfin-text";
              description = pyproject.description;
              license = (pkgsFor system).lib.licenses.mit;
            };
          };
        in
        {
          inherit jellyfin-text;
          default = jellyfin-text;
        }
      );

      apps = forAllSystems (system: {
        default = {
          type = "app";
          program = nixpkgs.lib.getExe self.packages.${system}.default;
          meta = {
            description = pyproject.description;
          };
        };
      });

      checks = forAllSystems (
        system:
        let
          pkgs = pkgsFor system;
        in
        {
          unittests = pkgs.runCommand "jellyfin-text-unittests"
            {
              nativeBuildInputs = [ pkgs.python3 ];
            }
            ''
              export PYTHONPATH=${self}/src
              python3 -m unittest discover -s ${self}/tests -v
              touch $out
            '';
        }
      );

      devShells = forAllSystems (system: {
        default = (pkgsFor system).mkShell {
          packages = [ (pkgsFor system).python3 ];
        };
      });
    };
}
