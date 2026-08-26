%% Plot a hardware-contiguous 81920-point Linien Scope capture
% The CSV comment header is parsed automatically. The script verifies the
% expected column count and plots every signal contained in the export.

clear;
close all;
clc;

csvFile = ...
    'C:\Users\Lenovo\AppData\Local\linien\linien\scope_frame_exports\scope_contiguous_81920_20260825_095756_799166.csv';

scriptDirectory = fileparts(mfilename('fullpath'));
outputDirectory = fullfile(fileparts(scriptDirectory), 'outputs', ...
    'matlab_scope_plots');
if ~isfolder(outputDirectory)
    mkdir(outputDirectory);
end

%% Read comment metadata and determine where numeric data begins
fileId = fopen(csvFile, 'rt');
assert(fileId >= 0, 'Cannot open CSV file: %s', csvFile);
cleanupObject = onCleanup(@() fclose(fileId));

headerLineCount = 0;
metadata = struct();
while true
    currentPosition = ftell(fileId);
    lineText = fgetl(fileId);
    if ~ischar(lineText) || ~startsWith(strtrim(lineText), '#')
        fseek(fileId, currentPosition, 'bof');
        break;
    end

    headerLineCount = headerLineCount + 1;
    content = strtrim(extractAfter(strtrim(lineText), 1));
    separatorPosition = strfind(content, ':');
    if ~isempty(separatorPosition)
        key = matlab.lang.makeValidName(strtrim(content(1:separatorPosition(1)-1)));
        valueText = strtrim(content(separatorPosition(1)+1:end));
        numericValue = str2double(valueText);
        if ~isnan(numericValue)
            metadata.(key) = numericValue;
        else
            metadata.(key) = valueText;
        end
    end
end
clear cleanupObject;

data = readmatrix(csvFile, 'NumHeaderLines', headerLineCount);
data = data(~all(isnan(data), 2), :);

expectedColumns = 9;
assert(size(data, 2) == expectedColumns, ...
    'Expected %d numeric columns, but read %d.', expectedColumns, size(data, 2));

sampleIndex       = data(:, 1);
timeSeconds       = data(:, 2);
amplitudeACounts  = data(:, 3);
amplitudeAVpp     = data(:, 4);
amplitudeBCounts  = data(:, 5);
amplitudeBVpp     = data(:, 6);
errorSignal       = data(:, 7);
errorSignalQ10    = data(:, 8);
auxiliarySignal   = data(:, 9);

pointCount = size(data, 1);
assert(pointCount == 81920, ...
    'Expected 81920 contiguous points, but read %d.', pointCount);
assert(all(diff(sampleIndex) == 1), ...
    'sample_index is not consecutive; the CSV is not gap-free.');

sampleInterval = median(diff(timeSeconds));
timeMilliseconds = timeSeconds * 1e3;
errorFromQ10 = errorSignalQ10 / 2^10;

%% Draw all exported signals
figureHandle = figure('Color', 'w', 'Position', [80, 60, 1500, 950]);
layout = tiledlayout(4, 1, 'TileSpacing', 'compact', 'Padding', 'compact');

nexttile;
plot(timeMilliseconds, amplitudeAVpp, 'Color', [0.00, 0.45, 0.74], ...
    'LineWidth', 1.0);
hold on;
plot(timeMilliseconds, amplitudeBVpp, 'Color', [0.85, 0.33, 0.10], ...
    'LineWidth', 1.0);
grid on;
ylabel('Amplitude (V_{pp})');
legend('Channel A', 'Channel B', 'Location', 'best');
title('Calibrated amplitude signals');

nexttile;
plot(timeMilliseconds, errorSignal, 'Color', [0.49, 0.18, 0.56], ...
    'LineWidth', 1.0);
hold on;
plot(timeMilliseconds, errorFromQ10, '--', 'Color', [0.20, 0.20, 0.20], ...
    'LineWidth', 0.8);
grid on;
ylabel('Error signal');
legend('CSV error signal', 'Q10 / 1024', 'Location', 'best');
title('Error signal and exact Q10 reconstruction');

nexttile;
plot(timeMilliseconds, amplitudeACounts, 'Color', [0.00, 0.45, 0.74], ...
    'LineWidth', 1.0);
hold on;
plot(timeMilliseconds, amplitudeBCounts, 'Color', [0.85, 0.33, 0.10], ...
    'LineWidth', 1.0);
grid on;
ylabel('Amplitude (counts)');
legend('Channel A', 'Channel B', 'Location', 'best');
title('Restored FPGA amplitude counts');

nexttile;
plot(timeMilliseconds, auxiliarySignal, 'Color', [0.47, 0.67, 0.19], ...
    'LineWidth', 1.0);
grid on;
xlabel('Time (ms)');
ylabel('Auxiliary raw');
title('Auxiliary signal');

linkaxes(findall(layout, 'Type', 'axes'), 'x');
xlim([timeMilliseconds(1), timeMilliseconds(end)]);

continuityText = getMetadataText(metadata, 'continuity_verified', 'unknown');
titleText = sprintf(['Hardware-contiguous Scope capture: %d points, ' ...
    '\\Deltat = %.0f ns, duration = %.6f ms, continuity = %s'], ...
    pointCount, sampleInterval * 1e9, ...
    (timeSeconds(end) - timeSeconds(1) + sampleInterval) * 1e3, ...
    continuityText);
title(layout, titleText, 'FontWeight', 'bold');

[~, csvBaseName] = fileparts(csvFile);
pngFile = fullfile(outputDirectory, [csvBaseName, '_curves.png']);
figureFile = fullfile(outputDirectory, [csvBaseName, '_curves.fig']);
exportgraphics(figureHandle, pngFile, 'Resolution', 200);
savefig(figureHandle, figureFile);

fprintf('Read %d consecutive samples from:\n%s\n', pointCount, csvFile);
fprintf('Sample interval: %.0f ns\n', sampleInterval * 1e9);
fprintf('Displayed duration: %.6f ms\n', ...
    (timeSeconds(end) - timeSeconds(1) + sampleInterval) * 1e3);
fprintf('Channel A: %.6g to %.6g Vpp\n', min(amplitudeAVpp), max(amplitudeAVpp));
fprintf('Channel B: %.6g to %.6g Vpp\n', min(amplitudeBVpp), max(amplitudeBVpp));
fprintf('Error signal: %.6g to %.6g\n', min(errorSignal), max(errorSignal));
fprintf('Saved PNG: %s\n', pngFile);
fprintf('Saved FIG: %s\n', figureFile);

function text = getMetadataText(metadata, fieldName, fallback)
    if isfield(metadata, fieldName)
        value = metadata.(fieldName);
        if isnumeric(value)
            text = num2str(value);
        else
            text = char(value);
        end
    else
        text = fallback;
    end
end
