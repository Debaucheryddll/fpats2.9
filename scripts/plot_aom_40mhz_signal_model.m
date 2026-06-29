% Plot a simple time-domain model for the single-comb + 40 MHz AOM setup.
%
% The model uses pulse envelopes and the heterodyne beat term. It does not
% sample the 1550 nm optical carrier directly, because that would require
% sub-femtosecond sampling and would obscure the 40 MHz physics.

clear;
close all;
clc;

%% Parameters
frep = 250e6;                 % comb repetition rate, Hz
Trep = 1 / frep;              % 4 ns
fAOM = 40e6;                  % AOM frequency shift, Hz
pulseFwhm = 600e-15;          % power/correlation FWHM, s
discriminatorDelay = 1.5e-12; % delay between two discriminator peaks, s

powerSigma = pulseFwhm / (2 * sqrt(2 * log(2)));
phaseStep = 2 * pi * fAOM * Trep;

scriptDir = fileparts(mfilename("fullpath"));
repoRoot = fileparts(scriptDir);
outputDir = fullfile(repoRoot, "outputs");
if ~exist(outputDir, "dir")
    mkdir(outputDir);
end

%% 1. Envelope of one pulse pair
tZoom = linspace(-3e-12, 3e-12, 2001);
armA = sqrt(gaussian_power(tZoom, 0, powerSigma));
armB = sqrt(gaussian_power(tZoom, 0, powerSigma));

%% 2. Pulse-to-pulse AOM phase evolution
nPulses = 0:24;
tPulses = nPulses * Trep;
relativePhase = mod(2 * pi * fAOM * tPulses, 2 * pi);
relativePhaseDeg = relativePhase * 180 / pi;

%% 3. Heterodyne beat sampled by the pulse train
tBeat = linspace(0, 100e-9, 5000);
continuousBeat = cos(2 * pi * fAOM * tBeat);
pulseBeatSamples = cos(2 * pi * fAOM * tPulses);

%% 4. Delay scan: two discriminator power envelopes
delay = linspace(-3e-12, 3e-12, 3001);
centerA = -discriminatorDelay / 2;
centerB = discriminatorDelay / 2;
powerA = gaussian_power(delay, centerA, powerSigma);
powerB = gaussian_power(delay, centerB, powerSigma);
sumPower = powerA + powerB;
timingError = (sqrt(powerA) - sqrt(powerB)) ./ (sqrt(powerA) + sqrt(powerB) + eps);

%% Figure
fig = figure("Color", "w", "Name", "Single-comb AOM 40 MHz signal model");
fig.Position = [80, 80, 1250, 850];
layout = tiledlayout(fig, 2, 2, "TileSpacing", "compact", "Padding", "compact");

nexttile(layout);
plot(tZoom * 1e12, armA, "LineWidth", 1.8);
hold on;
plot(tZoom * 1e12, armB, "--", "LineWidth", 1.8);
grid on;
xlabel("time around one pulse (ps)");
ylabel("normalized field envelope");
title("Pulse envelopes: AOM shifts phase, not arrival time");
legend("no AOM arm", "40 MHz AOM arm", "Location", "best");

nexttile(layout);
stem(nPulses, relativePhaseDeg, "filled", "LineWidth", 1.3);
grid on;
xlabel("pulse index");
ylabel("relative phase (deg)");
title(sprintf("AOM phase step per pulse = %.1f deg", phaseStep * 180 / pi));
ylim([0, 360]);

nexttile(layout);
plot(tBeat * 1e9, continuousBeat, "Color", [0.2, 0.2, 0.2], "LineWidth", 1.2);
hold on;
stem(tPulses * 1e9, pulseBeatSamples, "filled", "LineWidth", 1.0);
grid on;
xlabel("time (ns)");
ylabel("normalized beat");
title("BPD heterodyne term at 40 MHz");
legend("continuous 40 MHz reference", "pulse-pair samples", "Location", "best");

nexttile(layout);
plot(delay * 1e12, powerA, "LineWidth", 1.8);
hold on;
plot(delay * 1e12, powerB, "LineWidth", 1.8);
plot(delay * 1e12, sumPower / max(sumPower), "k--", "LineWidth", 1.2);
yyaxis right;
plot(delay * 1e12, timingError, "Color", [0.55, 0.0, 0.55], "LineWidth", 1.2);
ylabel("normalized timing error");
ylim([-1.05, 1.05]);
yyaxis left;
grid on;
xlabel("delay-line offset (ps)");
ylabel("normalized 40 MHz power");
title("Delay scan: two 600 fs FWHM discriminator peaks");
legend("Power A", "Power B", "sum power", "timing error", "Location", "best");

sgtitle(sprintf("frep = %.0f MHz, fAOM = %.0f MHz, pulse FWHM = %.0f fs, peak spacing = %.1f ps", ...
    frep / 1e6, fAOM / 1e6, pulseFwhm / 1e-15, discriminatorDelay / 1e-12));

pngPath = fullfile(outputDir, "aom_40mhz_signal_model.png");
figPath = fullfile(outputDir, "aom_40mhz_signal_model.fig");
exportgraphics(fig, pngPath, "Resolution", 200);
savefig(fig, figPath);

fprintf("Saved figure to:\n%s\n%s\n", pngPath, figPath);

function y = gaussian_power(t, center, sigma)
    y = exp(-0.5 * ((t - center) / sigma) .^ 2);
end
