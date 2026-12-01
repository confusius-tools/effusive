function [peak, elementIndex] = rfPeakProjection(RF, nSamples, apodization, options)
% Peak absolute RF sample per depth and channel over a whole ensemble.
%
% The result is meant for spotting A/D clipping. Each value is the largest
% absolute sample seen at that depth and channel in any acquisition of the
% ensemble, divided by that channel's receive apodization. The division refers
% every channel to unit receive gain, so a single clipping level applies to all of
% them: the A/D converter saturates at `Receive.Apod * fullScale` in the stored
% data, which is `fullScale` once divided by the apodization.
%
% Parameters
% ----------
% RF : int16
%     Raw ensemble `[nSamples * nAcquisitions, nChannels]`, one block of
%     `nSamples` rows per TX/RX event.
% nSamples : int
%     Rows per TX/RX event.
% apodization : double
%     Receive apodization per transducer element, in element order. Elements
%     with a zero apodization do not receive and give zero. If its length does
%     not match the channel count (or `connectorMap`), unit apodization is used.
% isIQ : logical, default: true
%     Whether consecutive row pairs are I and Q samples. They are merged by
%     taking the larger peak, so the result has `nSamples / 2` rows.
% connectorMap : double, default: []
%     System channel for each transducer element (`Trans.ConnectorES`). When
%     given, columns are reordered to element order.
% stride : int, default: 1
%     Use every `stride`-th acquisition only. Larger values are faster but can
%     miss rare clipping.
%
% Returns
% -------
% peak : int16
%     Peak absolute sample at unit receive gain, saturated at `intmax('int16')`,
%     with `nSamples` (or `nSamples / 2` for IQ) rows and one column per channel
%     (or per element when `connectorMap` is given).
% elementIndex : double
%     Transducer element behind each column of `peak`, so that element positions
%     can be looked up. This is `1:nChannels` when no `connectorMap` is given.
%
% Notes
% -----
% The reduction runs on the int16 array directly, with no envelope computation
% and no copy of the ensemble when `stride` is 1.
arguments
    RF (:, :) int16
    nSamples (1, 1) double {mustBeInteger, mustBePositive}
    apodization (1, :) double
    options.isIQ (1, 1) logical = true
    options.connectorMap (1, :) double = []
    options.stride (1, 1) double {mustBeInteger, mustBePositive} = 1
end
    nRows = size(RF, 1);
    nChannels = size(RF, 2);
    if mod(nRows, nSamples) ~= 0
        error( ...
            'effusive:rfPeakProjection:badShape', ...
            'RF has %d rows, which is not a multiple of nSamples (%d).', ...
            nRows, nSamples ...
        );
    end
    nAcquisitions = nRows / nSamples;

    rfBlocks = reshape(RF, nSamples, nAcquisitions, nChannels);
    if options.stride > 1
        rfBlocks = rfBlocks(:, 1:options.stride:end, :);
    end

    % The most negative int16 has no positive counterpart, so go through double.
    highest = max(rfBlocks, [], 2);
    lowest = min(rfBlocks, [], 2);
    peak = reshape(max(double(highest), -double(lowest)), nSamples, nChannels);

    if options.isIQ && mod(nSamples, 2) == 0
        peak = max(peak(1:2:end, :), peak(2:2:end, :));
    end

    % Element order, so that a column lines up with its apodization value.
    elementApodization = apodization;
    elementIndex = 1:nChannels;
    if ~isempty(options.connectorMap)
        valid = options.connectorMap >= 1 & options.connectorMap <= nChannels;
        elementIndex = find(valid);
        peak = peak(:, options.connectorMap(valid));
        if numel(apodization) == numel(options.connectorMap)
            elementApodization = apodization(valid);
        else
            elementApodization = ones(1, nnz(valid));
        end
    elseif numel(apodization) ~= nChannels
        elementApodization = ones(1, nChannels);
    end

    active = elementApodization > 0;
    gain = ones(1, numel(elementApodization));
    gain(active) = elementApodization(active);
    peak = peak ./ gain;
    peak(:, ~active) = 0;

    peak = int16(min(round(peak), double(intmax('int16'))));
end
