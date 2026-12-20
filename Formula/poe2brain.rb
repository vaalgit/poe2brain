class Poe2brain < Formula
  desc "Path of Exile 2 game data, headless PoB2 calculations and MCP server"
  homepage "https://github.com/lifan-builds/poe2brain"
  url "https://files.pythonhosted.org/packages/31/ed/5edf235ec757eb117552fa266af0289e37c6e9b1ec18618c0552ae1c3cb8/poe2brain-0.10.0-py3-none-any.whl", using: :nounzip
  version "0.10.0"
  sha256 "4fd2156c22e421a8aaee0e5e310cd917e28eee20d8f39c5cc63253ac147c9987"
  license "GPL-3.0-only"

  depends_on "python@3.13"
  depends_on "uv"

  def install
    system "uv", "venv", "--python", Formula["python@3.13"].opt_bin/"python3.13", libexec
    system "uv", "pip", "install", "--python", libexec/"bin/python", Dir["*.whl"].fetch(0)
    bin.install_symlink libexec/"bin/poe2", libexec/"bin/poe2brain-mcp"
    bin.install_symlink libexec/"bin/poe2" => "poe2brain"
  end

  test do
    ENV["POE2BRAIN_NO_UPDATE_CHECK"] = "1"
    assert_match version.to_s, shell_output("#{bin}/poe2brain --version")
    assert JSON.parse(shell_output("#{bin}/poe2 version --json"))["gamedata_db_ready"]
  end
end
