% Plot a 15 nm CWDM-filtered 250 MHz optical frequency comb near 1550 nm.
% The passband is 7.5 nm on each side of the 1550 nm center wavelength.
%
% The optical carrier near 193 THz is removed in the time-domain model. The
% plotted time-domain field is the slowly varying envelope obtained from the
% comb teeth after the CWDM filter. With zero relative spectral phase this is
% the transform-limited pulse shape; measured pulses can be broader if the
% comb has residual dispersion or other spectral phase.

clear;
close all;
clc;

%% Parameters
c = 299792458;
lambdaCenterNm = 1550.0;
filterBandwidthNm = 15.0;
frep = 250e6;
Trep = 1 / frep;

% A practical flat-top CWDM filter has finite transition regions. These
% values are only for visualization and can be changed to match measured data.
edgeRollNm = 0.30;
rippleDbPk = 0.15;

scriptDir = fileparts(mfilename("fullpath"));
repoRoot = fileparts(scriptDir);
outputDir = fullfile(repoRoot, "outputs");
if ~exist(outputDir, "dir")
    mkdir(outputDir);
end

%% Frequency comb teeth under the CWDM passband
lambdaLeftNm = lambdaCenterNm - filterBandwidthNm / 2;
lambdaRightNm = lambdaCenterNm + filterBandwidthNm / 2;
lambdaFlatLeftNm = lambdaLeftNm + edgeRollNm;
lambdaFlatRightNm = lambdaRightNm - edgeRollNm;

nuCenter = c / (lambdaCenterNm * 1e-9);
nuLow = c / (lambdaRightNm * 1e-9);
nuHigh = c / (lambdaLeftNm * 1e-9);

kMin = ceil((nuLow - nuCenter) / frep);
kMax = floor((nuHigh - nuCenter) / frep);
k = kMin:kMax;
nuTeeth = nuCenter + k * frep;
lambdaTeethNm = c ./ nuTeeth * 1e9;
relativeFreqThz = (nuTeeth - nuCenter) / 1e12;

powerEnvelope = flat_top_envelope(lambdaTeethNm, ...
    lambdaLeftNm, lambdaFlatLeftNm, lambdaFlatRightNm, lambdaRightNm);
rippleDb = rippleDbPk * sin(2 * pi * (lambdaTeethNm - lambdaCenterNm) / 1.4);
toothPower = powerEnvelope .* db2lin(rippleDb);
toothPower = toothPower / max(toothPower);
toothAmp = sqrt(toothPower);

lineSpacingPm = (lambdaCenterNm * 1e-9)^2 / c * frep * 1e12;
opticalBandwidthThz = (nuHigh - nuLow) / 1e12;
nTeeth = numel(k);

%% Time-domain transform-limited pulse envelope
% Place tooth amplitudes on a frequency grid with spacing frep. The inverse
% FFT gives one pulse period of the slowly varying envelope.
Nfft = 2^nextpow2(8 * nTeeth);
X = zeros(1, Nfft);
for idx = 1:nTeeth
    bin = mod(k(idx), Nfft) + 1;
    X(bin) = toothAmp(idx);
end

field = ifft(X) * Nfft;
intensity = abs(field) .^ 2;
intensity = intensity / max(intensity);

tPeriod = ((0:Nfft - 1) - Nfft / 2) / Nfft * Trep;
intensityPeriod = fftshift(intensity);

nPeriods = -2:2;
tTrain = [];
iTrain = [];
for n = nPeriods
    tTrain = [tTrain, tPeriod + n * Trep]; %#ok<AGROW>
    iTrain = [iTrain, intensityPeriod]; %#ok<AGROW>
end

zoomMask = abs(tPeriod) <= 8e-12;
tZoom = tPeriod(zoomMask);
iZoom = intensityPeriod(zoomMask);
pulseFwhm = estimate_fwhm(tZoom, iZoom);

%% Representative teeth for readable plots
nShownFull = min(151, nTeeth);
shownFullIdx = unique(round(linspace(1, nTeeth, nShownFull)));

zoomSpanNm = 0.050;
zoomToothMask = abs(lambdaTeethNm - lambdaCenterNm) <= zoomSpanNm / 2;

%% Figure
fig = figure("Color", "w", "Name", "7.5 nm CWDM filtered comb: frequency and time domain");
fig.Position = [80, 80, 1300, 900];
layout = tiledlayout(fig, 2, 2, "TileSpacing", "compact", "Padding", "compact");

nexttile(layout);
stem(relativeFreqThz(shownFullIdx), toothPower(shownFullIdx), "filled", ...
    "MarkerSize", 3.0, "LineWidth", 0.9);
hold on;
lambdaDenseNm = linspace(lambdaLeftNm - 0.6, lambdaRightNm + 0.6, 1600);
nuDense = c ./ (lambdaDenseNm * 1e-9);
plot((nuDense - nuCenter) / 1e12, flat_top_envelope(lambdaDenseNm, ...
    lambdaLeftNm, lambdaFlatLeftNm, lambdaFlatRightNm, lambdaRightNm), ...
    "k--", "LineWidth", 1.2);
grid on;
xlabel("relative optical frequency (THz)");
ylabel("relative power");
title(sprintf("15 nm CWDM passband, showing %d representative teeth", numel(shownFullIdx)));
ylim([0, 1.15]);

nexttile(layout);
stem(lambdaTeethNm(zoomToothMask), toothPower(zoomToothMask), "filled", ...
    "MarkerSize", 3.5, "LineWidth", 1.0);
grid on;
xlabel("wavelength (nm)");
ylabel("relative tooth power");
title(sprintf("Local comb-tooth zoom near %.1f nm, spacing %.3f pm", ...
    lambdaCenterNm, lineSpacingPm));
xlim([lambdaCenterNm - zoomSpanNm / 2, lambdaCenterNm + zoomSpanNm / 2]);
ylim([0, 1.15]);

nexttile(layout);
plot(tTrain * 1e9, iTrain, "LineWidth", 1.3);
hold on;
xline(0, "k--", "LineWidth", 1.0);
xline(Trep * 1e9, "k--", "LineWidth", 1.0);
text(0.16, 0.86, "pulse n", "Units", "normalized", "FontSize", 10);
text(0.40, 0.86, "pulse n+1", "Units", "normalized", "FontSize", 10);
grid on;
xlabel("time (ns)");
ylabel("normalized intensity");
title(sprintf("Pulse train: adjacent pulses separated by %.1f ns", Trep * 1e9));
xlim([-2, 10]);
ylim([0, 1.05]);

nexttile(layout);
plot(tZoom * 1e12, iZoom, "LineWidth", 1.5);
hold on;
plot(tZoom * 1e12, iZoom, "--", "LineWidth", 1.2);
xline(-pulseFwhm * 0.5e12, "k:", "LineWidth", 1.0);
xline(pulseFwhm * 0.5e12, "k:", "LineWidth", 1.0);
grid on;
xlabel("time around pulse center (ps)");
ylabel("normalized intensity");
title(sprintf("Single-pulse detail, transform-limited FWHM %.2f ps", pulseFwhm * 1e12));
legend("pulse n", "pulse n+1 after subtracting 4 ns period", "FWHM markers", ...
    "Location", "best");
xlim([-6, 6]);
ylim([0, 1.05]);

sgtitle(sprintf("%.1f nm center, %.1f nm CWDM, %.0f MHz frep: about %d teeth, optical bandwidth %.2f THz", ...
    lambdaCenterNm, filterBandwidthNm, frep / 1e6, nTeeth, opticalBandwidthThz));

allAxes = findall(fig, "Type", "axes");
for ax = reshape(allAxes, 1, [])
    ax.Toolbar.Visible = "off";
end

pngPath = fullfile(outputDir, "cwdm_filtered_comb_time_frequency.png");
figPath = fullfile(outputDir, "cwdm_filtered_comb_time_frequency.fig");
exportgraphics(fig, pngPath, "Resolution", 200);
savefig(fig, figPath);

fprintf("Saved figure to:\n%s\n%s\n", pngPath, figPath);
fprintf("Center wavelength: %.1f nm\n", lambdaCenterNm);
fprintf("CWDM bandwidth: %.1f nm, optical bandwidth: %.3f THz\n", ...
    filterBandwidthNm, opticalBandwidthThz);
fprintf("Comb repetition rate: %.0f MHz, period: %.3f ns\n", ...
    frep / 1e6, Trep * 1e9);
fprintf("Approximate comb-tooth spacing near 1550 nm: %.3f pm\n", lineSpacingPm);
fprintf("Number of modeled comb teeth in the %.1f nm passband: %d\n", filterBandwidthNm, nTeeth);
fprintf("Transform-limited pulse FWHM from this spectrum: %.3f ps\n", pulseFwhm * 1e12);

function y = flat_top_envelope(lambdaNm, leftEdgeNm, leftFlatNm, rightFlatNm, rightEdgeNm)
    rise = smoothstep((lambdaNm - leftEdgeNm) / (leftFlatNm - leftEdgeNm));
    fall = 1 - smoothstep((lambdaNm - rightFlatNm) / (rightEdgeNm - rightFlatNm));
    y = rise .* fall;
end

function y = smoothstep(x)
    x = min(max(x, 0), 1);
    y = x .^ 2 .* (3 - 2 * x);
end

function y = db2lin(xDb)
    y = 10 .^ (xDb / 10);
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
