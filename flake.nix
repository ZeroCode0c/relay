{
  description = "Relay: send commands to any PC on your network with a one-liner and get the output back";

  inputs.nixpkgs.url = "github:nixos/nixpkgs/nixos-unstable";

  outputs = { self, nixpkgs }:
    let
      systems = [ "x86_64-linux" "aarch64-linux" "x86_64-darwin" "aarch64-darwin" ];
      forAll = f: nixpkgs.lib.genAttrs systems (system: f nixpkgs.legacyPackages.${system});
    in
    {
      packages = forAll (pkgs: rec {
        relay = pkgs.stdenvNoCC.mkDerivation {
          pname = "relay";
          version = "unstable";
          src = self;
          nativeBuildInputs = [ pkgs.makeWrapper ];
          buildInputs = [ pkgs.bash pkgs.python3 ]; # patchShebangs targets
          dontBuild = true;
          doCheck = true;
          nativeCheckInputs = [ pkgs.python3 pkgs.curl pkgs.bash ];
          # Server, API, runners, one-liners in bash and i18n. (Watch mode with sudo, Chromium,
          # PowerShell and install.sh need things the build sandbox doesn't have.)
          checkPhase = ''
            runHook preCheck
            patchShebangs bin
            HOME=$TMPDIR python3 tests/smoke.py 1 2 3 4 5 6 7 8 9 10 16 19
            runHook postCheck
          '';
          # Read-only install: data goes to $RELAY_HOME or ~/.local/share/relay.
          installPhase = ''
            runHook preInstall
            mkdir -p $out/share/relay $out/bin
            cp -r app.py static i18n bin skills $out/share/relay/
            makeWrapper $out/share/relay/bin/relay $out/bin/relay \
              --prefix PATH : ${pkgs.lib.makeBinPath [ pkgs.python3 pkgs.curl ]}
            runHook postInstall
          '';
          meta = {
            description = "Send commands to any PC on your network with a one-liner and get the output back";
            homepage = "https://github.com/ZeroCode0c/relay";
            license = pkgs.lib.licenses.mit;
            mainProgram = "relay";
          };
        };
        default = relay;
      });
    };
}
