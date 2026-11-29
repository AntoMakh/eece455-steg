# Resume the frozen experiment. Do not tune against this opened holdout.
# Requires an editable project install with [dev,diffusion,image-benchmark,browser-benchmark].
param(
    [string]$Python = "data/generated/detection-review-env/Scripts/python.exe",
    [string]$Study = "data/generated/lsb_benchmark/lsb-fourier-open-images",
    [string]$Browser = "C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe"
)
$ErrorActionPreference = "Stop"
Push-Location (Join-Path $PSScriptRoot "../..")
try {
    $fresh = "data/raw/lsb_benchmark/open-images-diffusion-lsb/covers.csv"
    $freshAbsolute = Join-Path (Get-Location).Path $fresh
    $exclusions = @()
    Get-ChildItem data/raw/lsb_benchmark -Recurse -Filter '*.csv' |
        Where-Object { $_.FullName -ne [IO.Path]::GetFullPath($freshAbsolute) } |
        Sort-Object FullName |
        ForEach-Object { $exclusions += @('--exclude-covers', $_.FullName) }
    if (-not (Test-Path $fresh)) {
        & $Python experiments/image/prepare_open_images.py --output data/raw/lsb_benchmark/open-images-diffusion-lsb @exclusions
        if ($LASTEXITCODE -ne 0) { throw "Holdout preparation failed." }
    }
    $training = "data/generated/lsb_benchmark/residual-hybrid-training"
    & $Python -m image_analysis.train_residual --study $Study --output-dir $training --browser-executable $Browser
    if ($LASTEXITCODE -ne 0) { throw "Training or frozen-artifact verification failed." }
    if (-not $env:LACKRYPT_DIFFUSION_MODEL_PATH) {
        $env:LACKRYPT_DIFFUSION_MODEL_PATH = (Resolve-Path data/generated/diffusion-detector-model).Path
    }
    & $Python -m image_analysis.benchmark_hybrid --training-dir $training --test-covers $fresh `
        --clic-covers data/raw/lsb_benchmark/clic-lsb-holdout/professional/covers.csv `
        --clic-covers data/raw/lsb_benchmark/clic-lsb-holdout/mobile/covers.csv `
        @exclusions --output-dir data/generated/lsb_benchmark/diffusion-lsb-residual `
        --browser-executable $Browser --workers 2 --publish
    if ($LASTEXITCODE -ne 0) { throw "Benchmark failed; verified checkpoints were retained." }
}
finally { Pop-Location }
