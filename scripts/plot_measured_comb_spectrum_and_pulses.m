% Plot a measured-like optical frequency comb spectrum and its
% transform-limited time-domain pulse shape.
%
% The spectrum is an approximate flat-top model based on the attached OSA
% photo: 1525.5-1575.5 nm span, centered near 1550.5 nm, with a flat passband
% and steep roll-off. The OSA power spectrum alone does not determine the
% real pulse shape, because spectral phase is unknown. The time-domain pulse
% below assumes all comb teeth have zero relative phase.

clear;
close all;
clc;

%% Parameters estimated from the OSA photo
c = 299792458;
frep = 250e6;
Trep = 1 / frep;

lambdaCenterNm = 1550.5;
lambdaStartNm = 1525.5;
lambdaStopNm = 1575.5;

% Approximate passband from the photo. Adjust these four values if you want
% the model to match a calibrated OSA trace more tightly.
leftRollStartNm = 1536.2;
leftFlatStartNm = 1540.0;
rightFlatEndNm = 1562.8;
rightRollEndNm = 1566.6;

plateauDbm = -31.5;
noiseFloorDbm = -82.0;
osaResNm = 0.2;

rng(7);

scriptDir = fileparts(mfilename("fullpath"));
repoRoot = fileparts(scriptDir);
outputDir = fullfile(repoRoot, "outputs");
if ~exist(outputDir, "dir")
    mkdir(outputDir);
end

%% OSA-like envelope over the full measured span
lambdaNm = linspace(lambdaStartNm, lambdaStopNm, 2500);
envLin = flat_top_envelope(lambdaNm, leftRollStartNm, leftFlatStartNm, rightFlatEndNm, rightRollEndNm);
envLin = max(envLin, db2lin(noiseFloorDbm - plateauDbm));

% Add a small deterministic ripple to make the model resemble a real OSA
% trace without changing the main bandwidth.
rippleDb = 0.18 * sin(2 * pi * (lambdaNm - lambdaCenterNm) / 7.5) ...
    + 0.05 * sin(2 * pi * (lambdaNm - lambdaCenterNm) / 1.8);
osaDbm = plateauDbm + lin2db(envLin) + rippleDb;
osaDbm(envLin < 0.02) = noiseFloorDbm + 4.0 * randn(1, nnz(envLin < 0.02));

%% Comb teeth on the same envelope
nuCenter = c / (lambdaCenterNm * 1e-9);
nuStart = c / (lambdaStopNm * 1e-9);
nuStop = c / (lambdaStartNm * 1e-9);
kMin = ceil((nuStart - nuCenter) / frep);
kMax = floor((nuStop - nuCenter) / frep);
k = kMin:kMax;
nuTeeth = nuCenter + k * frep;
lambdaTeethNm = c ./ nuTeeth * 1e9;

toothEnvLin = flat_top_envelope(lambdaTeethNm, leftRollStartNm, leftFlatStartNm, rightFlatEndNm, rightRollEndNm);
toothPowerLin = toothEnvLin;
toothAmp = sqrt(toothPowerLin);

passbandMask = toothEnvLin > 1e-3;
nVisibleTeeth = nnz(passbandMask);
approxBandwidthThz = (c / (leftFlatStartNm * 1e-9) - c / (rightFlatEndNm * 1e-9)) / 1e12;
lineSpacingPm = (lambdaCenterNm * 1e-9)^2 / c * frep * 1e12;

%% Transform-limited pulse from comb coefficients
% Use a uniform frequency grid with spacing frep. The optical carrier is
% removed, so the result is the slowly varying pulse envelope.
Nfft = 2^nextpow2(4 * numel(k));
X = zeros(1, Nfft);
for idx = 1:numel(k)
    bin = mod(k(idx), Nfft) + 1;
    X(bin) = toothAmp(idx);
end

field = ifft(X) * Nfft;
intensity = abs(field) .^ 2;
intensity = intensity / max(intensity);

tPeriod = ((0:Nfft-1) - Nfft / 2) / Nfft * Trep;
intensityShifted = fftshift(intensity);

% Repeat a few periods for a pulse-train view.
nPeriods = -2:2;
tTrain = [];
iTrain = [];
for n = nPeriods
    tTrain = [tTrain, tPeriod + n * Trep]; %#ok<AGROW>
    iTrain = [iTrain, intensityShifted]; %#ok<AGROW>
end

zoomMask = abs(tPeriod) <= 5e-12;
tZoom = tPeriod(zoomMask);
iZoom = intensityShifted(zoomMask);
pulseFwhmFs = estimate_fwhm(tZoom, iZoom) * 1e15;

%% Plot
fig = figure("Color", "w", "Name", "Measured-like 250 MHz comb spectrum and pulses");
fig.Position = [80, 80, 1280, 900];
layout = tiledlayout(fig, 2, 2, "TileSpacing", "compact", "Padding", "compact");

nexttile(layout);
plot(lambdaNm, osaDbm, "Color", [0.95, 0.72, 0.05], "LineWidth", 1.4);
grid on;
xlabel("wavelength (nm)");
ylabel("OSA power (dBm, approximate)");
title("OSA-like measured spectrum envelope");
xlim([lambdaStartNm, lambdaStopNm]);
ylim([-95, -25]);
text(1527.0, -31.5, sprintf("OSA resolution %.1f nm cannot resolve 250 MHz teeth", osaResNm), ...
    "FontSize", 9, "Color", [0.2, 0.2, 0.2]);

nexttile(layout);
zoomCenterNm = lambdaCenterNm;
zoomSpanNm = 0.04;
zoomToothMask = abs(lambdaTeethNm - zoomCenterNm) <= zoomSpanNm / 2;
stem(lambdaTeethNm(zoomToothMask), toothPowerLin(zoomToothMask), "filled", "LineWidth", 1.0);
grid on;
xlabel("wavelength (nm)");
ylabel("relative tooth power");
title(sprintf("Local comb teeth zoom: spacing %.3f pm", lineSpacingPm));
xlim([zoomCenterNm - zoomSpanNm / 2, zoomCenterNm + zoomSpanNm / 2]);
ylim([0, 1.15]);

nexttile(layout);
plot(tTrain * 1e9, iTrain, "LineWidth", 1.4);
grid on;
xlabel("time (ns)");
ylabel("normalized intensity");
title(sprintf("Pulse train, frep = %.0f MHz, period = %.1f ns", frep / 1e6, Trep * 1e9));
xlim([-8, 8]);
ylim([0, 1.05]);

nexttile(layout);
plot(tZoom * 1e15, iZoom, "LineWidth", 1.5);
grid on;
xlabel("time around pulse center (fs)");
ylabel("normalized intensity");
title(sprintf("Transform-limited pulse from spectrum, FWHM %.0f fs", pulseFwhmFs));
xlim([-2500, 2500]);
ylim([0, 1.05]);

sgtitle(sprintf("250 MHz comb near %.1f nm: about %d teeth in modeled passband, flat bandwidth %.1f THz", ...
    lambdaCenterNm, nVisibleTeeth, approxBandwidthThz));

pngPath = fullfile(outputDir, "measured_comb_spectrum_and_pulses.png");
figPath = fullfile(outputDir, "measured_comb_spectrum_and_pulses.fig");
exportgraphics(fig, pngPath, "Resolution", 200);
savefig(fig, figPath);

fprintf("Saved figure to:\n%s\n%s\n", pngPath, figPath);
fprintf("Estimated local comb spacing: %.3f pm at %.1f nm\n", lineSpacingPm, lambdaCenterNm);
fprintf("Modeled visible teeth: %d\n", nVisibleTeeth);
fprintf("Transform-limited pulse FWHM: %.1f fs\n", pulseFwhmFs);

function y = flat_top_envelope(lambdaNm, leftRollStartNm, leftFlatStartNm, rightFlatEndNm, rightRollEndNm)
    rise = smoothstep((lambdaNm - leftRollStartNm) / (leftFlatStartNm - leftRollStartNm));
    fall = 1 - smoothstep((lambdaNm - rightFlatEndNm) / (rightRollEndNm - rightFlatEndNm));
    y = rise .* fall;
end

function y = smoothstep(x)
    x = min(max(x, 0), 1);
    y = x .^ 2 .* (3 - 2 * x);
end

function y = db2lin(xDb)
    y = 10 .^ (xDb / 10);
end

function yDb = lin2db(y)
    yDb = 10 * log10(max(y, realmin));
end

function fwhm = estimate_fwhm(t, y)
    y = y / max(y);
    above = y >= 0.5;
    idx = find(above);
    if isempty(idx)
        fwhm = NaN;
        return;
    end
    leftIdx = idx(1);
    rightIdx = idx(end);
    tLeft = interp_halfmax(t, y, leftIdx - 1, leftIdx);
    tRight = interp_halfmax(t, y, rightIdx, rightIdx + 1);
    fwhm = tRight - tLeft;
end

function tHalf = interp_halfmax(t, y, idxA, idxB)
    idxA = max(1, min(numel(t), idxA));
    idxB = max(1, min(numel(t), idxB));
    if idxA == idxB || y(idxA) == y(idxB)
        tHalf = t(idxA);
        return;
    end
    tHalf = t(idxA) + (0.5 - y(idxA)) * (t(idxB) - t(idxA)) / (y(idxB) - y(idxA));
end
