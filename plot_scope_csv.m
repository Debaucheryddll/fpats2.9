%% Linien scope CSV plotting script
% Usage: change only csvFile below, then click Run in MATLAB.

csvFile = 'C:\Users\Lenovo\AppData\Local\linien\linien\scope_frame_exports\scope_contiguous_81920_20260826_151752_299073.csv';

%% Import data
assert(isfile(csvFile), 'CSV file does not exist:\n%s', csvFile);

% Count all leading '#'-prefixed metadata and column-name rows automatically.
fileId = fopen(csvFile, 'r');
assert(fileId ~= -1, 'Unable to open CSV file:\n%s', csvFile);
fileCleanup = onCleanup(@() fclose(fileId));

headerLineCount = 0;
while true
    currentLine = fgetl(fileId);
    if ~ischar(currentLine) || ~startsWith(strtrim(currentLine), '#')
        break;
    end
    headerLineCount = headerLineCount + 1;
end
clear fileCleanup;  % Close the file before readmatrix opens it.

values = readmatrix(csvFile, 'NumHeaderLines', headerLineCount);
assert(size(values, 2) == 9, ...
    'Expected 9 numeric columns, but found %d.', size(values, 2));
assert(~isempty(values), 'No numeric samples were found in the CSV file.');

% Column mapping from the Linien export format.
timeMs = values(:, 2) * 1e3;
amplitudeAVpp = values(:, 4);
amplitudeBVpp = values(:, 6);
errorSignal = values(:, 7);
auxiliarySignalRaw = values(:, 9);

%% Draw curves
fig = figure('Color', 'w', 'Position', [100, 100, 1200, 820]);
layout = tiledlayout(fig, 3, 1, ...
    'TileSpacing', 'compact', 'Padding', 'compact');

ax1 = nexttile(layout);
plot(ax1, timeMs, amplitudeAVpp, 'LineWidth', 0.9, ...
    'DisplayName', 'Amplitude A');
hold(ax1, 'on');
plot(ax1, timeMs, amplitudeBVpp, 'LineWidth', 0.9, ...
    'DisplayName', 'Amplitude B');
hold(ax1, 'off');
ylabel(ax1, 'Amplitude (Vpp)');
legend(ax1, 'Location', 'best');
grid(ax1, 'on');

ax2 = nexttile(layout);
plot(ax2, timeMs, errorSignal, 'Color', [0.85, 0.33, 0.10], ...
    'LineWidth', 0.9);
ylabel(ax2, 'Error signal');
grid(ax2, 'on');

ax3 = nexttile(layout);
plot(ax3, timeMs, auxiliarySignalRaw, 'Color', [0.49, 0.18, 0.56], ...
    'LineWidth', 0.9);
xlabel(ax3, 'Time (ms)');
ylabel(ax3, 'Auxiliary (raw)');
grid(ax3, 'on');

linkaxes([ax1, ax2, ax3], 'x');
xlim(ax1, [timeMs(1), timeMs(end)]);
title(layout, sprintf('Scope frame: %d samples, duration %.6f ms', ...
    size(values, 1), timeMs(end) - timeMs(1)));

%% Save an editable MATLAB figure and a PNG preview
[~, csvBaseName] = fileparts(csvFile);
outputFolder = fileparts(mfilename('fullpath'));
outputFig = fullfile(outputFolder, [csvBaseName, '_plot.fig']);
outputPng = fullfile(outputFolder, [csvBaseName, '_plot.png']);

savefig(fig, outputFig);
exportgraphics(fig, outputPng, 'Resolution', 180);

fprintf('Loaded %d samples from:\n%s\n', size(values, 1), csvFile);
fprintf('Editable MATLAB figure saved to:\n%s\n', outputFig);
fprintf('PNG preview saved to:\n%s\n', outputPng);
