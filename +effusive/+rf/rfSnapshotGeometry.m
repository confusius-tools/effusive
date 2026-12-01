function geometry = rfSnapshotGeometry(ReceiveSpec, Trans, soundSpeed, nColumns, options)
% Physical spacing and origin of the RF snapshot, for display.
%
% The snapshot has one row per `samplesPerRow` stored samples and one column per
% transducer element. Its geometry comes from the receive setup and the element
% positions rather than from the reconstructed image, so it holds for any probe,
% depth and sampling mode.
%
% Parameters
% ----------
% ReceiveSpec : struct
%     EchoFrame receive specification; `Fs` (stored sample rate [Hz]) and
%     `startDepthMm` are used.
% Trans : struct
%     Verasonics transducer structure; `ElementPos(:, 1)` (lateral element
%     positions), `units` and `frequency` are used.
% soundSpeed : float
%     Speed of sound [m/s].
% nColumns : int
%     Number of columns in the snapshot.
% samplesPerRow : int, default: 1
%     Stored samples merged into one row. It is 2 when I/Q pairs are merged.
% elementIndex : double, default: []
%     Transducer element behind each column, in column order. Empty means the
%     first `nColumns` elements.
%
% Returns
% -------
% geometry : struct
%     Fields `depthStartMm`, `depthStepMm`, `lateralStartMm` and `lateralStepMm`,
%     in millimetres. The lateral axis is centred on the array, like
%     `Trans.ElementPos`.
%
% Notes
% -----
% The lateral step is the mean spacing between the first and last column. It is
% exact for a linear array. For a curved array it is the chord spacing.
arguments
    ReceiveSpec (1, 1) struct
    Trans (1, 1) struct
    soundSpeed (1, 1) double {mustBePositive}
    nColumns (1, 1) double {mustBeInteger, mustBePositive}
    options.samplesPerRow (1, 1) double {mustBeInteger, mustBePositive} = 1
    options.elementIndex (1, :) double = []
end
    sampleRate = double(ReceiveSpec.Fs);

    % Echoes travel to the reflector and back, so one sample spans half a
    % sampling period of path.
    geometry.depthStepMm = options.samplesPerRow * soundSpeed / (2 * sampleRate) * 1e3;
    geometry.depthStartMm = double(ReceiveSpec.startDepthMm);

    elementX = double(Trans.ElementPos(:, 1));
    if isfield(Trans, 'units') && strcmp(Trans.units, 'wavelengths')
        wavelengthMm = soundSpeed / (double(Trans.frequency) * 1e6) * 1e3;
        elementX = elementX * wavelengthMm;
    end

    elementIndex = options.elementIndex;
    if isempty(elementIndex)
        elementIndex = 1:nColumns;
    end
    elementIndex = elementIndex(elementIndex >= 1 & elementIndex <= numel(elementX));

    if numel(elementIndex) >= 2
        columnX = elementX(elementIndex);
        geometry.lateralStartMm = columnX(1);
        geometry.lateralStepMm = (columnX(end) - columnX(1)) / (numel(columnX) - 1);
    else
        % No positions to go by: show one millimetre per column.
        geometry.lateralStartMm = 0;
        geometry.lateralStepMm = 1;
    end
end
