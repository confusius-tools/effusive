function channels = channelsOffTag(RF, nSamples, event)
% Return the channels whose time tag differs from most channels' at one event.
%
% Parameters
% ----------
% RF : int16 matrix
%     One ensemble, `[nSamples * nEvents, nChannels]`, as VSX hands it over.
% nSamples : int
%     Rows per TX/RX event.
% event : int
%     Event to read, counted from 0 as EchoFrame reports it.
%
% Returns
% -------
% channels : double row vector
%     Columns (from 1) whose tag is not the most common one.
%
% Notes
% -----
% The hardware writes a 32-bit tag into the first two samples of every channel,
% low word first. Which channels lose it tells a fault of one acquisition board
% (a contiguous block) from one spread over the system.

    arguments
        RF {mustBeA(RF, 'int16')}
        nSamples (1, 1) double {mustBeInteger, mustBePositive}
        event (1, 1) double {mustBeInteger, mustBeNonnegative}
    end

    row = event * nSamples + 1;
    lo = double(typecast(RF(row, :), 'uint16'));
    hi = double(typecast(RF(row + 1, :), 'uint16'));
    tags = lo + 65536 * hi;
    channels = find(tags ~= mode(tags));
end
